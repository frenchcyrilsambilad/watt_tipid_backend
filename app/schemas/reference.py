"""
Reference data schemas: appliance presets and dated electricity rates
"""

from datetime import date, datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator
from app.constants.appliance import APPLIANCE_CATEGORIES
from app.schemas.reference_source import ReferenceSource

RateStatus = Literal["upcoming", "current", "past"]


def _validate_category(value: str) -> str:
    if value not in APPLIANCE_CATEGORIES:
        raise ValueError(f"Category must be one of: {', '.join(APPLIANCE_CATEGORIES)}")
    return value


def _strip_required(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("This field can't be blank")
    return value


class AppliancePresetCreate(ReferenceSource):
    """Admin request to add a common appliance households can pick from"""

    name: str = Field(..., min_length=1, max_length=80)
    category: str
    wattage_watts: float = Field(..., gt=0, le=10000)
    daily_usage_hours: float = Field(..., gt=0, le=24)
    is_active: bool = True

    _strip_name = field_validator("name")(_strip_required)
    _check_category = field_validator("category")(_validate_category)


class AppliancePresetUpdate(ReferenceSource):
    """Admin request to edit a preset; omitted fields stay unchanged"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    category: Optional[str] = None
    wattage_watts: Optional[float] = Field(default=None, gt=0, le=10000)
    daily_usage_hours: Optional[float] = Field(default=None, gt=0, le=24)
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: Optional[str]) -> Optional[str]:
        """Trim and reject a blank name"""
        return None if value is None else _strip_required(value)

    @field_validator("category")
    @classmethod
    def check_category(cls, value: Optional[str]) -> Optional[str]:
        """Only the household appliance categories are allowed"""
        return None if value is None else _validate_category(value)


class AppliancePresetResponse(ReferenceSource):
    """Appliance preset with its estimated monthly kWh"""

    id: str
    name: str
    category: str
    wattage_watts: float
    daily_usage_hours: float
    monthly_kwh: float
    is_active: bool
    updated_at: datetime


class ElectricityRateCreate(ReferenceSource):
    """Admin request to record a provider's rate from a given date"""

    provider: str = Field(..., min_length=1, max_length=60)
    rate_php_per_kwh: float = Field(..., gt=0, le=100)
    effective_from: date
    notes: str = Field(default="", max_length=300)

    _strip_provider = field_validator("provider")(_strip_required)

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str) -> str:
        """Trim surrounding whitespace"""
        return value.strip()


class ElectricityRateUpdate(ReferenceSource):
    """Admin request to edit a rate. Rates already in effect only accept notes."""

    rate_php_per_kwh: Optional[float] = Field(default=None, gt=0, le=100)
    effective_from: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=300)

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: Optional[str]) -> Optional[str]:
        """Trim surrounding whitespace"""
        return None if value is None else value.strip()


class ElectricityRateResponse(ReferenceSource):
    """Rate record with its derived effective period"""

    id: str
    provider: str
    rate_php_per_kwh: float
    unit: str
    effective_from: str
    effective_to: Optional[str] = Field(
        default=None,
        description="Last day the rate applied (the day before the next rate); null if open-ended",
    )
    status: RateStatus
    notes: str
    updated_at: datetime


class CurrentRateResponse(ReferenceSource):
    """The rate a provider charges today, for households"""

    provider: str
    rate_php_per_kwh: float
    unit: str
    effective_from: str
    notes: str
