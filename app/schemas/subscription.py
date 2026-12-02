"""Plan snapshots and subscription state. Money is stored as integer PHP centavos."""

from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

FeatureKey = Literal["estimates", "bill_scanning", "saved_chats", "savings_tips", "savings_reports", "printable_guide", "replacement_comparison", "challenge"]
PaymentMode = Literal["test", "live"]
PaidPlanCode = Literal["standard", "premium"]
ALL_FEATURES: list[FeatureKey] = ["estimates", "bill_scanning", "saved_chats", "savings_tips", "savings_reports", "printable_guide", "replacement_comparison", "challenge"]


class PlanFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)
    monthly_price_centavos: int = Field(ge=0, le=100000000, strict=True)
    appliance_limit: int | None = Field(default=None, ge=1, le=10000, strict=True)
    included_features: list[FeatureKey] = Field(default_factory=list, max_length=8)
    is_published: bool = False

    @field_validator("name", "description", mode="before")
    @classmethod
    def trim_text(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Use text")
        return value.strip()

    @field_validator("included_features")
    @classmethod
    def unique_features(cls, value: list[FeatureKey]) -> list[FeatureKey]:
        return list(dict.fromkeys(value))


class PlanCreate(PlanFields):
    code: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")


class PlanUpdate(PlanFields):
    expected_version: int = Field(ge=1, strict=True)


class DemoPlan(PlanFields):
    model_config = ConfigDict(extra="ignore")
    code: str
    version: int
    demo_only: bool = True
    access_enforced: bool = False


class PlanSnapshot(BaseModel):
    code: str
    name: str
    version: int
    monthly_price_centavos: int
    appliance_limit: int | None = None
    included_features: list[FeatureKey] = Field(default_factory=list)


def free_plan() -> DemoPlan:
    """Legacy access stays available until the group approves feature restrictions."""
    return DemoPlan(code="free", name="Free", version=1, monthly_price_centavos=0,
                    description="Existing household access. Final plan restrictions are not enabled.",
                    included_features=ALL_FEATURES, is_published=True)


_TRACKING: list[FeatureKey] = ["estimates", "bill_scanning", "savings_tips"]
_ANALYSIS: list[FeatureKey] = [*_TRACKING, "saved_chats", "savings_reports", "printable_guide"]
_APPROVED_PLANS = (
    DemoPlan(code="free", name="Free", version=2, monthly_price_centavos=0,
             appliance_limit=10, included_features=_TRACKING, is_published=True, access_enforced=True,
             description="Track up to 10 appliances, scan bills and see savings tips."),
    DemoPlan(code="standard", name="Standard", version=2, monthly_price_centavos=9900,
             appliance_limit=25, included_features=_ANALYSIS, is_published=True, access_enforced=True,
             description="Track up to 25 appliances, compare bills and get personalized help from the AI Advisor."),
    DemoPlan(code="premium", name="Premium", version=2, monthly_price_centavos=19900,
             appliance_limit=50, included_features=ALL_FEATURES, is_published=True, access_enforced=True,
             description="Track up to 50 appliances and compare replacements, estimated savings and payback."),
)


def approved_plans() -> list[DemoPlan]:
    return [plan.model_copy(deep=True) for plan in _APPROVED_PLANS]


def approved_plan(code: str) -> DemoPlan | None:
    return next((plan.model_copy(deep=True) for plan in _APPROVED_PLANS if plan.code == code), None)


def approved_free_plan() -> DemoPlan:
    return _APPROVED_PLANS[0].model_copy(deep=True)


class DemoAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_version: int = Field(ge=0, strict=True)
    acknowledge_demo: Literal[True]


class DemoActivation(DemoAction):
    plan_code: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")
    expected_plan_version: int = Field(ge=1, strict=True)


class DemoEvent(BaseModel):
    request_id: str
    kind: Literal["activation", "cancellation"]
    subscription_id: str
    plan: PlanSnapshot
    amount_centavos: int
    created_at: datetime
    period_start: datetime
    period_end: datetime
    demo_only: Literal[True] = True


class SubscriptionState(BaseModel):
    version: int
    status: Literal["free", "active", "cancelled", "expired"]
    current_plan: PlanSnapshot
    subscription_id: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    demo_only: bool = True
    real_payments_enabled: bool = False
    payment_mode: Literal["demo", "test", "live"] = "demo"
    # Test mode is served by WattTipid's PayMongo checkout simulator, not api.paymongo.com
    payment_simulator: bool = False
    access_enforced: bool = False
    message: str = "Demonstration only. No money is charged and current feature access is unchanged."


class DemoReceipt(BaseModel):
    event: DemoEvent
    state: SubscriptionState
    replayed: bool
    demo_only: Literal[True] = True


class DemoHistory(BaseModel):
    events: list[DemoEvent]
    total: int
    offset: int
    limit: int
    demo_only: Literal[True] = True
