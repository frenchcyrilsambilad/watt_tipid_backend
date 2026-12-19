"""
Energy and Appliance schemas/DTOs
"""

from typing import List, Optional
from pydantic import BaseModel, Field, field_validator
from app.database.models import ApplianceInDB


class ApplianceCreate(BaseModel):
    """Schema for registering a new appliance"""

    name: str = Field(..., description="Appliance name (e.g. Air Conditioner)")
    category: str = Field(
        ...,
        description=(
            "Category (Kitchen | Cooling | Entertainment | Laundry | "
            "Lighting | Devices | Other)"
        ),
    )
    wattage_watts: float = Field(
        ..., gt=0, description="Appliance power rating in watts"
    )
    daily_usage_hours: float = Field(
        ..., gt=0, le=24, description="Average run hours per day"
    )
    quantity: int = Field(
        default=1, gt=0, strict=True, description="Positive whole number of identical units"
    )
    duty_cycle_percent: int = Field(
        default=100, ge=1, le=100,
        description="Percent of the on-hours the appliance draws its rated watts (e.g. ~40 for a refrigerator)",
    )
    days_per_week: int = Field(
        default=7, ge=1, le=7, description="Days per week the appliance is used"
    )
    icon: Optional[str] = Field(
        "plug",
        deprecated=True,
        description="[DEPRECATED] Legacy icon identifier string",
    )


class ApplianceUpdate(BaseModel):
    """Schema for modifying an existing appliance"""

    name: Optional[str] = Field(None, description="Appliance name")
    category: Optional[str] = Field(None, description="Category")
    wattage_watts: Optional[float] = Field(
        None, gt=0, description="Appliance power rating in watts"
    )
    daily_usage_hours: Optional[float] = Field(
        None, gt=0, le=24, description="Average run hours per day"
    )
    icon: Optional[str] = Field(
        None,
        deprecated=True,
        description="[DEPRECATED] Legacy icon identifier string",
    )
    is_active: Optional[bool] = Field(None, description="Toggle active status")
    quantity: Optional[int] = Field(
        default=None, gt=0, strict=True,
        description="Positive whole number of units; omit to keep the saved value",
    )
    duty_cycle_percent: Optional[int] = Field(
        default=None, ge=1, le=100,
        description="Percent of on-hours at rated watts; omit to keep the saved value",
    )
    days_per_week: Optional[int] = Field(
        default=None, ge=1, le=7, description="Days used per week; omit to keep the saved value"
    )

    @field_validator("quantity", mode="before")
    @classmethod
    def quantity_cannot_be_null(cls, value):
        """Omission preserves quantity; an explicit null is not a quantity."""
        if value is None:
            raise ValueError("quantity must be a positive whole number")
        return value


class ApplianceResponse(ApplianceInDB):
    """DTO for outbound appliance details (includes computed monthly_kwh)"""

    monthly_kwh: float = Field(
        ..., description="Calculated monthly energy usage in kWh"
    )


class CategoryShare(BaseModel):
    """Energy consumption share per appliance category"""

    category: str
    kwh: float
    percentage: float


class MonthlyTrendItem(BaseModel):
    """Historical energy snapshot item for trend graphs"""

    month: str = Field(..., description="YYYY-MM format")
    kwh: float
    cost: float
    source_bill_id: Optional[str] = None
    is_bill_linked: bool = False


class MonthlyTrendCreate(BaseModel):
    """Schema for manually logging or updating a monthly energy trend record"""

    month: str = Field(
        ...,
        pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
        description="Month in YYYY-MM format",
    )
    kwh: float = Field(..., gt=0, le=100000, allow_inf_nan=False, description="Monthly energy consumption in kWh")
    cost_php: Optional[float] = Field(
        None, ge=0, le=10000000, allow_inf_nan=False, description="Optional total bill cost in PHP"
    )


class EnergySummaryResponse(BaseModel):
    """Aggregated projection DTO for the dashboard/summary"""

    estimated_monthly_cost: float = Field(
        ..., description="Projected monthly cost in PHP"
    )
    total_monthly_kwh: float = Field(
        ..., description="Total monthly energy consumption in kWh"
    )
    appliance_count: int = Field(..., description="Number of active appliance records")
    appliance_unit_count: int = Field(
        default=0, ge=0, description="Total identical units across active appliance records"
    )
    estimation_days: int = Field(
        default=30, description="Usage days assumed by the monthly projection"
    )
    electricity_rate_php_kwh: float = Field(
        ..., description="Electricity rate in PHP/kWh used for estimate"
    )
    energy_saving_score: int = Field(
        ..., ge=0, le=100, description="Calculated saving score"
    )
    score_status: str = Field(
        ..., description="Score status tag (Excellent | Good | Fair | Needs Work)"
    )
    category_shares: List[CategoryShare] = Field(
        ..., description="Breakdown of energy consumption by category"
    )
    monthly_trend: List[MonthlyTrendItem] = Field(
        ..., description="Historical energy logs for trend graphs"
    )
