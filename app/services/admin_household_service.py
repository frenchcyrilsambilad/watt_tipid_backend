"""
Admin household data maintenance: a household's appliances and bill history
"""

import logging
from typing import Optional

from fastapi import HTTPException, status
from pydantic import ValidationError

from app.database.models import AuditCategory, UserInDB
from app.repositories.audit_log import AuditLogRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.user import UserRepository
from app.schemas.admin_household import (
    AdminHouseholdResponse,
    AdminMonthlyEnergyUpdate,
    MonthlyEnergyRecord,
)
from app.schemas.auth import User
from app.schemas.energy import ApplianceResponse, ApplianceUpdate
from app.services.admin_user_service import to_admin_user_response
from app.services.appliance_service import ApplianceService
from app.services.dashboard_service import DashboardService
from app.services.bill_service import BillService
from app.schemas.bill import BillCreate

logger = logging.getLogger(__name__)


class AdminHouseholdService:
    """Lets admins review and correct a household's data.

    Every change is scoped to the household's own user ID and goes through the
    same services households use, so records can't move to another household
    or month, and saving tips are marked out of date as usual.
    """

    def __init__(
        self,
        user_repo: UserRepository,
        energy_repo: MonthlyEnergyRepository,
        appliance_service: ApplianceService,
        dashboard_service: DashboardService,
        audit_repo: AuditLogRepository,
        bill_service: BillService | None = None,
    ):
        self.user_repo = user_repo
        self.energy_repo = energy_repo
        self.appliance_service = appliance_service
        self.dashboard_service = dashboard_service
        self.audit = audit_repo
        self.bill_service = bill_service

    def _get_user_or_404(self, user_id: str) -> UserInDB:
        user = self.user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )
        return user

    def get_household(self, user_id: str) -> AdminHouseholdResponse:
        """A household's account, appliances and bill history"""
        user = self._get_user_or_404(user_id)
        records = self.energy_repo.get_user_trends(user_id)
        return AdminHouseholdResponse(
            user=to_admin_user_response(user),
            electricity_rate_php_kwh=user.settings.electricity_rate_php_kwh,
            appliances=self.appliance_service.get_appliances(user_id),
            monthly_energy=[
                MonthlyEnergyRecord(**record.model_dump()) for record in records
            ],
        )

    def update_appliance(
        self, admin: User, user_id: str, appliance_id: str, data: ApplianceUpdate
    ) -> ApplianceResponse:
        """Correct one of the household's appliances"""
        user = self._get_user_or_404(user_id)
        updated = self.appliance_service.update_appliance(user_id, appliance_id, data)
        self.audit.record(
            admin, AuditCategory.HOUSEHOLD_DATA, "household.appliance.update",
            f"Corrected {user.email}'s appliance \"{updated.name}\"", appliance_id,
        )
        logger.info(
            "Admin %s updated appliance %s of user %s", admin.id, appliance_id, user_id
        )
        return updated

    def deactivate_appliance(self, admin: User, user_id: str, appliance_id: str) -> None:
        """Remove an appliance the same way the household would (soft delete)"""
        user = self._get_user_or_404(user_id)
        self.appliance_service.delete_appliance(user_id, appliance_id)
        self.audit.record(
            admin, AuditCategory.HOUSEHOLD_DATA, "household.appliance.remove",
            f"Removed an appliance from {user.email}", appliance_id,
        )
        logger.info(
            "Admin %s removed appliance %s of user %s", admin.id, appliance_id, user_id
        )

    def update_month(
        self, admin: User, user_id: str, month: str, data: AdminMonthlyEnergyUpdate
    ) -> MonthlyEnergyRecord:
        """Correct an existing month's kWh or bill amount, keeping its original rate"""
        user = self._get_user_or_404(user_id)
        record = self.energy_repo.get_trend(user_id, month)
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No bill record for {month}",
            )

        rate: Optional[float] = record.rate_php_kwh
        cost = (
            data.cost_php
            if data.cost_php is not None
            else data.kwh * (rate if rate is not None else user.settings.electricity_rate_php_kwh)
        )
        if record.is_bill_linked and self.bill_service is not None:
            bill = self.bill_service.bill_repo.get_for_user(record.source_bill_id or "", user_id)
            if not bill:
                raise HTTPException(409, "The bill changed. Reload the household before correcting it.")
            try:
                correction = BillCreate.model_validate(dict(
                    provider=bill.provider, billing_period_start=bill.billing_period_start,
                    billing_period_end=bill.billing_period_end, billing_days=bill.billing_days,
                    kwh=data.kwh, amount_due_php=cost, due_date=bill.due_date, source=bill.source,
                    edited_fields=sorted(set(bill.edited_fields) | {"kwh", "amount_due_php"}),
                    replace_existing=True, expected_bill_id=bill.id, expected_updated_at=bill.updated_at))
            except ValidationError as exc:
                raise HTTPException(422, "This bill's dates or values need review in My Bills before its totals can be corrected.") from exc
            self.bill_service.save_bill(User(**user.model_dump(exclude={"password"})), correction)
            saved = self.energy_repo.get_trend(user_id, month)
            if saved is None:
                raise HTTPException(409, "The bill changed. Reload the household before correcting it.")
        else:
            saved = self.energy_repo.upsert_trend(
                user_id=user_id, month=month, kwh=data.kwh, cost_php=cost, rate_php_kwh=rate)
        logger.info("Admin %s corrected %s bill of user %s", admin.id, month, user_id)
        self.audit.record(
            admin, AuditCategory.HOUSEHOLD_DATA, "household.bill.update",
            f"Corrected {user.email}'s {month} bill to {data.kwh:g} kWh", user_id,
        )
        return MonthlyEnergyRecord(**saved.model_dump())

    def delete_month(self, admin: User, user_id: str, month: str) -> None:
        """Delete a month from the household's bill history"""
        user = self._get_user_or_404(user_id)
        self.dashboard_service.delete_monthly_trend(user_id, month)
        self.audit.record(
            admin, AuditCategory.HOUSEHOLD_DATA, "household.bill.delete",
            f"Deleted {user.email}'s {month} bill", user_id,
        )
        logger.info("Admin %s deleted %s bill of user %s", admin.id, month, user_id)
