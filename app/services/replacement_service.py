"""Compare equal usage using the household's saved rate and appliance inputs."""

from fastapi import HTTPException
from app.repositories.appliance import ApplianceRepository
from app.repositories.user import UserRepository
from app.schemas.replacement import ReplacementComparison, ReplacementInput
from app.schemas.reference_source import ReferenceSource
from app.utils.energy_calc import calculate_appliance_kwh


class ReplacementService:
    def __init__(self, appliances: ApplianceRepository, users: UserRepository):
        self.appliances = appliances
        self.users = users

    def compare(self, user_id: str, appliance_id: str, data: ReplacementInput) -> ReplacementComparison:
        appliance = self.appliances.get_by_id_and_user(appliance_id, user_id)
        if not appliance or not appliance.is_active:
            raise HTTPException(404, "Active appliance not found")
        user = self.users.get_by_id(user_id)
        if not user:
            raise HTTPException(404, "Household not found")
        if not data.replacement_name.strip():
            raise HTTPException(422, "Enter the replacement model or scenario name")
        rate = user.settings.electricity_rate_php_kwh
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
