"""Immutable, non-identifying calculation inputs for a recommendation batch."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class RecommendationBillBasis(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    provider: str
    billing_month: str
    billing_period_start: str
    billing_period_end: str
    period_days: int = Field(ge=1, le=63)
    kwh: float = Field(gt=0, allow_inf_nan=False)
    amount_due_php: float = Field(ge=0, allow_inf_nan=False)
    effective_total_price_php_kwh: float = Field(ge=0, allow_inf_nan=False)
    normalized_30_day_kwh: float = Field(gt=0, allow_inf_nan=False)
    normalized_30_day_amount_php: float = Field(ge=0, allow_inf_nan=False)


class RecommendationBasis(BaseModel):
    model_config = ConfigDict(frozen=True)
    version: Literal[1] = 1
    projection_days: Literal[30] = 30
    electricity_rate_php_kwh: float = Field(ge=0, allow_inf_nan=False)
    rate_source: Literal["household_settings", "default"]
    appliance_fingerprint: str
    projected_monthly_kwh: float = Field(ge=0, allow_inf_nan=False)
    projected_monthly_cost_php: float = Field(ge=0, allow_inf_nan=False)
    bill: RecommendationBillBasis | None = None
    is_estimate: Literal[True] = True
    explanation: str = (
        "Savings are 30-day appliance estimates using your configured electricity rate. "
        "The latest ended saved bill provides household context; its amount per kWh "
        "includes other charges and is not substituted for your configured rate. "
        "Completing a tip records an action, not measured or guaranteed bill savings."
    )
