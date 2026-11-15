"""Compare equal usage using the household's saved rate and appliance inputs."""

import re
from fastapi import HTTPException
from app.constants.replacement_models import REPLACEMENT_MODELS, SOURCE_REVIEWED_ON
from app.database.models import ApplianceInDB
from app.repositories.appliance import ApplianceRepository
from app.repositories.user import UserRepository
from app.schemas.replacement import ReplacementComparison, ReplacementInput, ReplacementRecommendation
from app.schemas.reference_source import ReferenceSource
from app.utils.energy_calc import calculate_appliance_kwh


class ReplacementService:
    def __init__(self, appliances: ApplianceRepository, users: UserRepository):
        self.appliances = appliances
        self.users = users

    def compare(self, user_id: str, appliance_id: str, data: ReplacementInput) -> ReplacementComparison:
        appliance, rate = self._inputs(user_id, appliance_id)
        return self._compare(appliance, rate, data)

    def recommendations(self, user_id: str, appliance_id: str) -> list[ReplacementRecommendation]:
        appliance, rate = self._inputs(user_id, appliance_id)
        candidates = []
        for model in REPLACEMENT_MODELS:
            if (appliance.category.strip().casefold() != model.category
                    or not re.search(model.name_pattern, appliance.name, flags=re.IGNORECASE)
                    or model.watts >= appliance.wattage_watts):
                continue
            data = ReplacementInput(
                replacement_name=model.name, replacement_wattage_watts=model.watts,
                source_name=model.source, source_url=model.url,
                source_checked_on=SOURCE_REVIEWED_ON, assumptions=model.fit_note,
            )
            result = self._compare(appliance, rate, data)
            if result.monthly_savings_php > 0:
                candidates.append(ReplacementRecommendation(**result.model_dump(), replacement_wattage_watts=model.watts))
        return candidates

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
        current = calculate_appliance_kwh(appliance.wattage_watts, appliance.daily_usage_hours, appliance.quantity)
        replacement = calculate_appliance_kwh(data.replacement_wattage_watts, appliance.daily_usage_hours, appliance.quantity)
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
                "Use comparable average operating watts. Nameplate maximum power is not measured average consumption.",
                "Refrigerators cycle and inverter air conditioners vary their power. Confirm with a model-specific energy label or meter.",
                "Age is context only: no automatic deterioration or inverter saving percentage is assumed.",
                "Purchase cost covers all replacement units. Installation, maintenance, financing and future rate changes are excluded.",
                "Negative savings mean higher estimated running costs. A missing payback means it cannot be established from these inputs.",
            ],
        )
