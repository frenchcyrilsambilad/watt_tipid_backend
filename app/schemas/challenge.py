"""A timed savings challenge backed by immutable bill evidence."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ChallengeStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    baseline_bill_id: UUID
    goal_reduction_percent: float = Field(default=10, gt=0, le=100, allow_inf_nan=False)
    request_id: UUID


class ChallengeComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    follow_up_bill_id: UUID


class BillSnapshot(BaseModel):
    id: str
    provider: str
    period_start: date
    period_end: date
    days: int
    day_count_source: Literal["printed", "date_range_inclusive"] = "date_range_inclusive"
    kwh: float
    amount_due_php: float
    kwh_per_day: float
    effective_rate_php_kwh: float


class ChallengeResult(BaseModel):
    kwh_saved: float
    amount_saved_php: float
    daily_kwh_saved: float
    daily_reduction_percent: float
    normalized_30_day_kwh_saved: float
    normalized_30_day_amount_saved_php: float
    usage_effect_php: float
    rate_and_other_charges_effect_php: float
    goal_achieved: bool
    explanation: str


class ChallengeResponse(BaseModel):
    id: str
    request_id: str
    status: Literal["active", "completed", "cancelled"]
    phase: Literal["in_progress", "awaiting_bill", "completed", "cancelled"]
    started_at: datetime
    ends_at: datetime
    finished_at: datetime | None = None
    days_elapsed: int
    days_remaining: int
    goal_reduction_percent: float
    target_daily_kwh: float
    baseline: BillSnapshot
    follow_up: BillSnapshot | None = None
    result: ChallengeResult | None = None
