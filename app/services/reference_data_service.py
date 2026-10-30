"""
Reference data business logic: appliance presets and dated electricity rates
"""

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from itertools import groupby
from typing import List

from fastapi import HTTPException, status

from app.database.models import AppliancePresetInDB, AuditCategory, ElectricityRateInDB
from app.repositories.audit_log import AuditLogRepository
from app.repositories.appliance_preset import AppliancePresetRepository
from app.repositories.electricity_rate import ElectricityRateRepository
from app.schemas.auth import User
from app.schemas.reference import (
    AppliancePresetCreate,
    AppliancePresetResponse,
    AppliancePresetUpdate,
    CurrentRateResponse,
    ElectricityRateCreate,
    ElectricityRateResponse,
    ElectricityRateUpdate,
    RateStatus,
)
from app.utils.energy_calc import calculate_appliance_kwh
from app.utils.ph_time import today_in_ph

logger = logging.getLogger(__name__)

RATE_LOCKED_DETAIL = (
    "This rate has already taken effect, so it's kept as history. "
    "Add a new rate with a later start date instead."
)


class ReferenceDataService:
    """Coordinates appliance presets and electricity rate history"""

    def __init__(
        self,
        preset_repo: AppliancePresetRepository,
        rate_repo: ElectricityRateRepository,
        audit_repo: AuditLogRepository,
    ):
        self.preset_repo = preset_repo
        self.rate_repo = rate_repo
        self.audit = audit_repo

    # --- Appliance presets ----------------------------------------------------

    @staticmethod
    def _preset_response(preset: AppliancePresetInDB) -> AppliancePresetResponse:
        return AppliancePresetResponse(
            **preset.model_dump(),
            monthly_kwh=calculate_appliance_kwh(
                preset.wattage_watts, preset.daily_usage_hours
            ),
        )

    def _get_preset_or_404(self, preset_id: str) -> AppliancePresetInDB:
        preset = self.preset_repo.get_by_id(preset_id)
        if not preset:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Appliance preset not found",
            )
        return preset

    def _ensure_unique_preset_name(self, name: str, exclude_id: str = "") -> None:
        existing = self.preset_repo.get_by_name(name)
        if existing and existing.id != exclude_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f'A preset named "{existing.name}" already exists',
            )

    def list_presets(self, active_only: bool) -> List[AppliancePresetResponse]:
        """Presets for admins (all) or households (active only)"""
        return [
            self._preset_response(p)
            for p in self.preset_repo.list_presets(active_only=active_only)
        ]

    def create_preset(
        self, admin: User, data: AppliancePresetCreate
    ) -> AppliancePresetResponse:
        """Add a common appliance"""
        self._ensure_unique_preset_name(data.name)
        preset = AppliancePresetInDB(
            id=str(uuid.uuid4()),
            created_by=admin.id,
            updated_by=admin.id,
            **data.model_dump(),
        )
        self.preset_repo.create(preset)
        logger.info("Admin %s created appliance preset %s", admin.id, preset.id)
        self.audit.record(
            admin, AuditCategory.REFERENCE, "preset.create",
            f"Added common appliance \"{preset.name}\"", preset.id,
        )
        return self._preset_response(preset)

    def update_preset(
        self, admin: User, preset_id: str, data: AppliancePresetUpdate
    ) -> AppliancePresetResponse:
        """Edit a preset"""
        preset = self._get_preset_or_404(preset_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)
        changes.update(data.mongo_source())
        if "name" in changes:
            self._ensure_unique_preset_name(changes["name"], exclude_id=preset_id)
        if changes:
            changes["updated_by"] = admin.id
            changes["updated_at"] = datetime.now(timezone.utc)
            self.preset_repo.update(preset_id, changes)
            logger.info("Admin %s updated appliance preset %s", admin.id, preset_id)
            edited = ", ".join(sorted(k for k in changes if not k.startswith("updated_")))
            self.audit.record(
                admin, AuditCategory.REFERENCE, "preset.update",
                f"Edited common appliance \"{preset.name}\": {edited}", preset_id,
            )
        return self._preset_response(self._get_preset_or_404(preset_id))

    def delete_preset(self, admin: User, preset_id: str) -> None:
        """Delete a preset; appliances households already added are unaffected"""
        preset = self._get_preset_or_404(preset_id)
        self.preset_repo.delete(preset_id)
        self.audit.record(
            admin, AuditCategory.REFERENCE, "preset.delete",
            f"Deleted common appliance \"{preset.name}\"", preset_id,
        )
        logger.info("Admin %s deleted appliance preset %s", admin.id, preset_id)

    # --- Electricity rates ----------------------------------------------------

    def _get_rate_or_404(self, rate_id: str) -> ElectricityRateInDB:
        rate = self.rate_repo.get_by_id(rate_id)
        if not rate:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Electricity rate not found",
            )
        return rate

    @staticmethod
    def _has_started(rate: ElectricityRateInDB) -> bool:
        return date.fromisoformat(rate.effective_from) <= today_in_ph()

    def _ensure_unique_start(
        self, provider: str, effective_from: str, exclude_id: str = ""
    ) -> None:
        if self.rate_repo.exists(provider, effective_from, exclude_id=exclude_id or None):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{provider} already has a rate starting on {effective_from}",
            )

    def list_rates(self) -> List[ElectricityRateResponse]:
        """Every rate record with its effective period and status"""
        today = today_in_ph()
        responses: List[ElectricityRateResponse] = []
        # Repository returns rates grouped by provider, newest first
        for _, provider_rates in groupby(self.rate_repo.list_rates(), key=lambda r: r.provider):
            next_start: date | None = None
            for rate in provider_rates:
                start = date.fromisoformat(rate.effective_from)
                end = next_start - timedelta(days=1) if next_start else None
                rate_status: RateStatus
                if start > today:
                    rate_status = "upcoming"
                elif end is not None and end < today:
                    rate_status = "past"
                else:
                    rate_status = "current"
                responses.append(
                    ElectricityRateResponse(
                        **rate.model_dump(),
                        effective_to=end.isoformat() if end else None,
                        status=rate_status,
                    )
                )
                next_start = start
        return responses

    def list_current_rates(self) -> List[CurrentRateResponse]:
        """The rate each provider charges today"""
        return [
            CurrentRateResponse(**r.model_dump())
            for r in self.list_rates()
            if r.status == "current"
        ]

    def create_rate(
        self, admin: User, data: ElectricityRateCreate
    ) -> ElectricityRateResponse:
        """Record a rate; earlier rates for the provider stay as history"""
        # Reuse the existing spelling so "veco" and "VECO" stay one provider
        provider = self.rate_repo.find_provider_name(data.provider) or data.provider
        effective_from = data.effective_from.isoformat()
        self._ensure_unique_start(provider, effective_from)

        rate = ElectricityRateInDB(
            id=str(uuid.uuid4()),
            provider=provider,
            rate_php_per_kwh=data.rate_php_per_kwh,
            effective_from=effective_from,
            notes=data.notes,
            **data.mongo_source(),
            created_by=admin.id,
            updated_by=admin.id,
        )
        self.rate_repo.create(rate)
        logger.info("Admin %s added %s rate from %s", admin.id, provider, effective_from)
        self.audit.record(
            admin, AuditCategory.REFERENCE, "rate.create",
            f"Added {provider} rate PHP {rate.rate_php_per_kwh}/kWh from {effective_from}", rate.id,
        )
        return self._rate_response(rate.id)

    def update_rate(
        self, admin: User, rate_id: str, data: ElectricityRateUpdate
    ) -> ElectricityRateResponse:
        """Edit an upcoming rate, or only the notes of a rate already in effect"""
        rate = self._get_rate_or_404(rate_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)
        changes.update(data.mongo_source())

        if self._has_started(rate) and set(changes) - {"notes", "source_name", "source_url", "source_checked_on", "assumptions"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=RATE_LOCKED_DETAIL
            )
        if "effective_from" in changes:
            changes["effective_from"] = changes["effective_from"].isoformat()
            self._ensure_unique_start(
                rate.provider, changes["effective_from"], exclude_id=rate_id
            )

        if changes:
            changes["updated_by"] = admin.id
            changes["updated_at"] = datetime.now(timezone.utc)
            self.rate_repo.update(rate_id, changes)
            logger.info("Admin %s updated rate %s", admin.id, rate_id)
            self.audit.record(
                admin, AuditCategory.REFERENCE, "rate.update",
                f"Edited {rate.provider} rate from {rate.effective_from}", rate_id,
            )
        return self._rate_response(rate_id)

    def delete_rate(self, admin: User, rate_id: str) -> None:
        """Delete an upcoming rate; rates in effect are kept as history"""
        rate = self._get_rate_or_404(rate_id)
        if self._has_started(rate):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=RATE_LOCKED_DETAIL
            )
        self.rate_repo.delete(rate_id)
        logger.info("Admin %s deleted upcoming rate %s", admin.id, rate_id)
        self.audit.record(
            admin, AuditCategory.REFERENCE, "rate.delete",
            f"Withdrew upcoming {rate.provider} rate from {rate.effective_from}", rate_id,
        )

    def _rate_response(self, rate_id: str) -> ElectricityRateResponse:
        """A rate's response, with its period worked out against its neighbours"""
        for rate in self.list_rates():
            if rate.id == rate_id:
                return rate
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Electricity rate not found"
        )
