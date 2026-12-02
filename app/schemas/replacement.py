"""Transparent, non-AI replacement scenarios; never a promise of savings."""

from pydantic import BaseModel, ConfigDict, Field
from app.schemas.reference_source import ReferenceSource


class ReplacementInput(ReferenceSource):
    model_config = ConfigDict(allow_inf_nan=False)
    replacement_name: str = Field(min_length=1, max_length=120)
    replacement_wattage_watts: float = Field(gt=0, le=10000)
    purchase_cost_php: float | None = Field(default=None, ge=0, le=10000000)
    existing_age_years: float | None = Field(default=None, ge=0, le=100)


class ReplacementComparison(BaseModel):
    appliance_id: str
    current_name: str
    replacement_name: str
    quantity: int
    daily_usage_hours: float
    projection_days: int = 30
    electricity_rate_php_kwh: float
    current_monthly_kwh: float
    replacement_monthly_kwh: float
    current_monthly_cost_php: float
    replacement_monthly_cost_php: float
    monthly_savings_kwh: float
    monthly_savings_php: float
    yearly_savings_php: float
    three_year_net_savings_php: float | None
    simple_payback_months: float | None
    purchase_cost_php: float | None
    existing_age_years: float | None
    source: ReferenceSource
    assumptions: list[str]
    is_estimate: bool = True


class ReplacementRecommendation(ReplacementComparison):
    replacement_wattage_watts: float
    affiliate_url: str | None = None
