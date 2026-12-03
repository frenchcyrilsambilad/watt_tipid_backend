"""PayMongo checkout and confirmed-payment reporting DTOs."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.subscription import PaidPlanCode, PaymentMode, PlanSnapshot


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_code: PaidPlanCode
    expected_plan_version: int = Field(ge=1, strict=True)
    request_id: UUID


class SimulatedPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_number: str = Field(min_length=12, max_length=23, pattern=r"^[0-9 -]+$")


class CheckoutResponse(BaseModel):
    id: str
    plan: PlanSnapshot
    mode: PaymentMode
    status: Literal["pending", "succeeded", "failed", "cancelled"]
    currency: Literal["PHP"] = "PHP"
    amount_centavos: int
    checkout_url: str | None = None
    paid_at: datetime | None = None
    period_end: datetime | None = None


class SubscriberPayment(BaseModel):
    checkout_id: str
    provider_payment_id: str
    plan_code: PaidPlanCode
    amount_centavos: int
    paid_at: datetime


class SubscriberRow(BaseModel):
    user_id: str
    subscriber_name: str
    plan_code: PaidPlanCode
    plan_name: str
    status: Literal["active", "expired", "changed_plan", "suspended", "closed"]
    amount_paid_centavos: int
    months_paid: int
    access_ends_at: datetime | None = None
    days_remaining: int = 0
    payments: list[SubscriberPayment]


class PaymentTotals(BaseModel):
    payments: int
    amount_centavos: int
    # Only confirmed live payments are revenue; test amounts stay out of it.
    revenue_centavos: int


class SubscriptionOverview(BaseModel):
    mode: PaymentMode
    generated_at: datetime
    households: int
    by_plan: dict[str, int]
    paying_subscribers: int
    expiring_within_7_days: int
    month_start: date
    this_month: PaymentTotals
    all_time: PaymentTotals


class CurrentPlan(BaseModel):
    user_id: str
    plan_code: str
    plan_name: str
    period_end: datetime | None = None
    days_remaining: int = 0


class SubscriberReport(BaseModel):
    title: str = "Subscriber payments"
    generated_at: datetime
    from_date: date
    to_date: date
    mode: PaymentMode
    plan: PaidPlanCode | None
    subscriber_count: int
    counts_by_plan: dict[PaidPlanCode, int]
    revenue_centavos: int
    test_volume_centavos: int
    rows: list[SubscriberRow]
