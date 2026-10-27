"""
Bill schemas: AI extraction results, reviewed bill entry and saved bills
"""

from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator
from app.database.models import BillSource
from app.utils.bill_period import bill_period_days

BillField = Literal[
    "provider", "billing_period_start", "billing_period_end", "kwh", "amount_due_php", "due_date", "billing_days"
]
MAX_PERIOD_DAYS = 62


class BillExtraction(BaseModel):
    """What the AI read from an uploaded bill, for the household to review before saving"""

    provider: Optional[str] = None
    billing_period_start: Optional[date] = None
    billing_period_end: Optional[date] = None
    kwh: Optional[float] = None
    amount_due_php: Optional[float] = None
    due_date: Optional[date] = None
    billing_days: Optional[int] = Field(default=None, ge=1, le=63)
    review_warnings: List[str] = Field(default_factory=list)
    missing_fields: List[BillField] = Field(
        default_factory=list, description="Fields the AI couldn't find; the household must enter them"
    )
    unclear_fields: List[BillField] = Field(
        default_factory=list, description="Fields the AI read but isn't sure about"
    )
    provider_from_profile: bool = Field(
        default=False, description="True when the provider came from the household profile, not the bill"
    )


class BillCreate(BaseModel):
    """A reviewed bill to save (scanned and checked, or typed in)"""

    provider: str = Field(..., min_length=1, max_length=120)
    billing_period_start: date
    billing_period_end: date
    kwh: float = Field(..., gt=0, le=100000, allow_inf_nan=False)
    amount_due_php: float = Field(..., ge=0, le=10_000_000, allow_inf_nan=False)
    due_date: date
    billing_days: Optional[int] = Field(default=None, ge=1, le=63)
    source: BillSource
    edited_fields: List[BillField] = Field(default_factory=list)
    replace_existing: bool = Field(
        default=False, description="Replace the household's bill for the same billing month"
    )
    expected_bill_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    expected_updated_at: Optional[datetime] = None

    @field_validator("provider")
    @classmethod
    def strip_provider(cls, value: str) -> str:
        """Trim and reject a blank provider"""
        value = value.strip()
        if not value:
            raise ValueError("Enter the electricity provider")
        return value

    @model_validator(mode="after")
    def check_dates(self) -> "BillCreate":
        """The period must make sense and the due date can't be before it starts"""
        if self.billing_period_end < self.billing_period_start:
            raise ValueError("The billing period must end after it starts")
        if (self.billing_period_end - self.billing_period_start).days > MAX_PERIOD_DAYS:
            raise ValueError(f"A billing period can't be longer than {MAX_PERIOD_DAYS} days")
        if self.due_date < self.billing_period_end:
            raise ValueError("The due date can't be before the billing period ends")
        bill_period_days(self.billing_period_start, self.billing_period_end, self.billing_days)
        self.edited_fields = sorted(set(self.edited_fields))
        if self.source == BillSource.MANUAL:
            self.edited_fields = []
        return self


class BillComparison(BaseModel):
    """How a bill compares with the household's previous saved bill"""

    previous_month: str
    kwh_change: float
    kwh_change_percent: Optional[float] = None
    amount_change_php: float
    amount_change_percent: Optional[float] = None


class BillResponse(BaseModel):
    """A saved bill"""

    id: str
    provider: str
    billing_period_start: date
    billing_period_end: date
    billing_month: str
    kwh: float
    amount_due_php: float
    due_date: date
    billing_days: Optional[int] = None
    period_days: int
    period_days_source: Literal["printed", "date_range_inclusive"]
    history_sync_pending: bool = False
    effective_rate_php_kwh: Optional[float] = None
    source: BillSource
    edited_fields: List[str]
    comparison: Optional[BillComparison] = None
    created_at: datetime
    updated_at: datetime
