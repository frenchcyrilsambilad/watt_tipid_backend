"""Compare equal usage using the household's saved rate and appliance inputs."""

import re
from urllib.parse import urlsplit
from fastapi import HTTPException
from app.core import config
from app.constants.replacement_models import REPLACEMENT_MODELS, SOURCE_REVIEWED_ON
from app.database.models import ApplianceInDB
from app.repositories.appliance import ApplianceRepository
from app.repositories.user import UserRepository
from app.schemas.replacement import ReplacementComparison, ReplacementInput, ReplacementRecommendation
from app.schemas.reference_source import ReferenceSource
from app.utils.energy_calc import calculate_appliance_kwh, usage_factor


class ReplacementService:
    def __init__(self, appliances: ApplianceRepository, users: UserRepository):
        self.appliances = appliances
        self.users = users

    def compare(self, user_id: str, appliance_id: str, data: ReplacementInput) -> ReplacementComparison:
        appliance, rate = self._inputs(user_id, appliance_id)
        return self._compare(appliance, rate, data)

    def recommendations(
        self, user_id: str, appliance_id: str, *, current_capacity: str | None = None,
        current_monthly_kwh: float | None = None, purchase_cost_php: float | None = None,
    ) -> list[ReplacementRecommendation]:
        appliance, rate = self._inputs(user_id, appliance_id)
        candidates = []
        for model in REPLACEMENT_MODELS:
            if (appliance.category.strip().casefold() != model.category
                    or not re.search(model.name_pattern, appliance.name, flags=re.IGNORECASE)):
                continue
            baseline = appliance
            if model.capacity is not None:
                hours = appliance.daily_usage_hours
                if (current_capacity != model.capacity or current_monthly_kwh is None or hours <= 0
                        or (model.capacity == "fridge_210l" and hours != 24)):
                    continue
                # Use measured or label kWh for a comparable 30-day period per unit.
                # Label/measured kWh already includes compressor cycling and is a daily figure.
                baseline = appliance.model_copy(update={
                    "wattage_watts": current_monthly_kwh * 1000 / (30 * hours),
                    "duty_cycle_percent": 100, "days_per_week": 7,
                })
            if model.watts >= baseline.wattage_watts:
                continue
            data = ReplacementInput(
                replacement_name=model.name, replacement_wattage_watts=model.watts,
                source_name=model.source, source_url=model.url,
                source_checked_on=SOURCE_REVIEWED_ON, assumptions=model.fit_note,
                purchase_cost_php=purchase_cost_php if model.capacity else None,
            )
            result = self._compare(baseline, rate, data)
            if model.capacity is not None:
                result.assumptions.insert(0, "Current monthly kWh per unit comes from the value you entered for the saved operating hours.")
            if result.monthly_savings_php > 0:
                link = getattr(config, model.affiliate_setting, "") if model.affiliate_setting else ""
                candidates.append(ReplacementRecommendation(
                    **result.model_dump(), replacement_wattage_watts=model.watts, affiliate_url=self._affiliate_url(link),
                ))
        return candidates

    @staticmethod
    def _affiliate_url(value: str) -> str | None:
        if not value or any(char.isspace() for char in value) or "\\" in value:
            return None
        try:
            parsed = urlsplit(value)
            if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
                return value
        except ValueError:
            pass
        return None

    def _inputs(self, user_id: str, appliance_id: str) -> tuple[ApplianceInDB, float]:
        appliance = self.appliances.get_by_id_and_user(appliance_id, user_id)
        if not appliance or not appliance.is_active:
            raise HTTPException(404, "Active appliance not found")
        user = self.users.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Household not found")
        return appliance, user.settings.electricity_rate_php_kwh

    @staticmethod
    def _compare(appliance: ApplianceInDB, rate: float, data: ReplacementInput) -> ReplacementComparison:
        if not data.replacement_name.strip():
            raise HTTPException(422, "Enter the replacement model or scenario name")
        duty, days = appliance.duty_cycle_percent, appliance.days_per_week
        current = calculate_appliance_kwh(appliance.wattage_watts, appliance.daily_usage_hours, appliance.quantity,
                                          duty_cycle_percent=duty, days_per_week=days)
        replacement = calculate_appliance_kwh(data.replacement_wattage_watts, appliance.daily_usage_hours, appliance.quantity,
                                              duty_cycle_percent=duty, days_per_week=days)
        savings = (current - replacement) * rate
        cost = data.purchase_cost_php
        return ReplacementComparison(
            appliance_id=appliance.id, current_name=appliance.name,
            replacement_name=data.replacement_name.strip(), quantity=appliance.quantity,
            daily_usage_hours=appliance.daily_usage_hours, electricity_rate_php_kwh=rate,
            current_monthly_kwh=round(current, 2), replacement_monthly_kwh=round(replacement, 2),
            current_monthly_cost_php=round(current * rate, 2),
            replacement_monthly_cost_php=round(replacement * rate, 2),
            monthly_savings_kwh=round(current - replacement, 2), monthly_savings_php=round(savings, 2),
            yearly_savings_php=round(savings * 12, 2),
            three_year_net_savings_php=round(savings * 36 - cost, 2) if cost is not None else None,
            simple_payback_months=round(cost / savings, 1) if cost is not None and savings > 0 else None,
            purchase_cost_php=cost, existing_age_years=data.existing_age_years,
            source=ReferenceSource(**data.model_dump()),
            assumptions=[
                "Same daily operating hours, unit quantity and household rate for both appliances; 30 days per month.",
                *([f"Both use your saved running share: {duty}% of on-time at rated watts, {days} day(s) a week."]
                  if usage_factor(duty, days) < 1 else []),
                "Use comparable average operating watts. Nameplate maximum power is not measured average consumption.",
                "Refrigerators cycle and inverter air conditioners vary their power. Confirm with a model-specific energy label or meter.",
                "Age is context only: no automatic deterioration or inverter saving percentage is assumed.",
                "Purchase cost covers all replacement units. Installation, maintenance, financing and future rate changes are excluded.",
                "Negative savings mean higher estimated running costs. A missing payback means it cannot be established from these inputs.",
            ],
        )
