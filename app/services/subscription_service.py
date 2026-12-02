"""Explicit demo activations, cancellation, immutable price snapshots and receipts."""

import calendar
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from uuid import uuid4
from fastapi import HTTPException
from app.core import config
from app.database.models import UserRole
from app.repositories.subscription import SubscriptionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.subscription import (
    DemoAction, DemoActivation, DemoEvent, DemoHistory, DemoPlan, DemoReceipt,
    PaymentMode, PlanCreate, PlanSnapshot, PlanUpdate, SubscriptionState, approved_free_plan,
    approved_plan, approved_plans, free_plan,
)
from app.utils.ph_time import PH_TIMEZONE

MAX_DEMO_EVENTS = 500


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def next_billing_date(start: datetime) -> datetime:
    """One calendar month; clamp month-end without inventing a 30-day billing month."""
    local = utc(start).astimezone(PH_TIMEZONE)
    month = local.month % 12 + 1
    year = local.year + int(local.month == 12)
    return local.replace(year=year, month=month, day=min(local.day, calendar.monthrange(year, month)[1])).astimezone(timezone.utc)


def active_current(account: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    current = account.get("current")
    if (current and current.get("status") == "active"
            and utc(current["period_start"]) <= utc(now) < utc(current["period_end"])):
        return current
    return None


def payment_mode() -> PaymentMode | None:
    if config.PAYMONGO_MODE == "test":
        return "test"
    if config.PAYMONGO_MODE == "live":
        return "live"
    return None


def access_enabled() -> bool:
    return payment_mode() is not None or config.DEMO_PLAN_LIMITS_ENABLED


def effective_plan(account: dict[str, Any], now: datetime) -> DemoPlan:
    """The agreed tier controls access while historical receipts retain their snapshots."""
    mode = payment_mode()
    if mode is not None:
        account = {"current": (account.get("paid") or {}).get(mode)}
    current = active_current(account, now)
    if current:
        plan = approved_plan(current["plan"]["code"])
        if plan:
            return plan
    return approved_free_plan()


class SubscriptionService:
    def __init__(self, repo: SubscriptionRepository, users: UserRepository,
                 clock: Callable[[], datetime] | None = None):
        self.repo = repo
        self.users = users
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def conflict(message: str) -> HTTPException:
        return HTTPException(409, message)

    def household(self, user_id: str, require_active: bool = False) -> None:
        user = self.users.get_by_id(user_id)
        if not user or user.role == UserRole.ADMIN:
            raise HTTPException(404, "Household not found")
        if require_active and not user.is_active:
            raise HTTPException(403, "This household account has been suspended")

    def plans(self, admin: bool = False) -> list[DemoPlan]:
        if payment_mode() is not None:
            return [plan.model_copy(update={"demo_only": False}) for plan in approved_plans()]
        if access_enabled():
            return approved_plans()
        return [free_plan(), *[DemoPlan(**p) for p in self.repo.list_plans(not admin)]]

    def create_plan(self, actor: User, data: PlanCreate) -> DemoPlan:
        if actor.role != UserRole.ADMIN:
            raise HTTPException(403, "Admin access required")
        if access_enabled():
            raise HTTPException(422, "The three approved capstone plans have fixed prices and features")
        if data.code == "free":
            raise HTTPException(422, "The existing Free plan is reserved until final access rules are approved")
        now = utc(self.clock())
        doc = dict(**data.model_dump(), version=1, created_by=actor.id, updated_by=actor.id,
                   created_at=now, updated_at=now)
        if not self.repo.create_plan(doc):
            raise self.conflict("A plan with this code already exists")
        return DemoPlan(**data.model_dump(), version=1)

    def update_plan(self, actor: User, code: str, data: PlanUpdate) -> DemoPlan:
        if actor.role != UserRole.ADMIN:
            raise HTTPException(403, "Admin access required")
        if access_enabled():
            raise HTTPException(422, "The three approved capstone plans have fixed prices and features")
        if code == "free":
            raise HTTPException(422, "Current Free access cannot be changed through the demo catalogue")
        if not self.repo.get_plan(code):
            raise HTTPException(404, "Plan not found")
        fields = data.model_dump(exclude={"expected_version"})
        fields.update(updated_by=actor.id, updated_at=utc(self.clock()))
        if not self.repo.update_plan(code, data.expected_version, fields):
            raise self.conflict("The plan changed. Reload it before saving")
        return DemoPlan(code=code, version=data.expected_version + 1,
                        **data.model_dump(exclude={"expected_version"}))

    def state(self, user_id: str) -> SubscriptionState:
        self.household(user_id)
        return self._state(self.repo.get_account_state(user_id))

    def _state(self, account: dict[str, Any]) -> SubscriptionState:
        now = self.clock()
        mode = payment_mode()
        if mode is not None:
            previous = (account.get("paid") or {}).get(mode)
            paid = active_current({"current": previous}, now)
            return SubscriptionState(
                version=account["version"],
                status="active" if paid else "expired" if previous else "free",
                current_plan=PlanSnapshot(**effective_plan(account, now).model_dump()),
                access_enforced=True, demo_only=False, real_payments_enabled=mode == "live",
                payment_mode=mode,
                subscription_id=paid["subscription_id"] if paid else None,
                period_start=utc(paid["period_start"]) if paid else None,
                period_end=utc(paid["period_end"]) if paid else None,
                payment_simulator=mode == "test" and config.PAYMONGO_SIMULATOR and bool(config.JWT_SECRET),
                message=("Test payments only. No real money is charged."
                         if mode == "test" else "One month of access per confirmed payment."),
            )
        current = active_current(account, now)
        if config.DEMO_PLAN_LIMITS_ENABLED:
            plan = effective_plan(account, now)
            previous = account.get("current")
            approved_status: Literal["active", "free", "cancelled", "expired"]
            if current and plan.code != "free":
                approved_status = "active"
            elif previous and previous.get("status") == "cancelled":
                approved_status = "cancelled"
            else:
                approved_status = "expired" if previous and not current else "free"
            return SubscriptionState(
                version=account["version"], status=approved_status,
                current_plan=PlanSnapshot(**plan.model_dump()), access_enforced=True,
                subscription_id=current["subscription_id"] if current and approved_status == "active" else None,
                period_start=utc(current["period_start"]) if current and approved_status == "active" else None,
                period_end=utc(current["period_end"]) if current and approved_status == "active" else None,
                message="Demo plans control your feature access. No money is charged.",
            )
        if current:
            return SubscriptionState(version=account["version"], status="active",
                current_plan=PlanSnapshot(**current["plan"]), subscription_id=current["subscription_id"],
                period_start=utc(current["period_start"]), period_end=utc(current["period_end"]))
        previous = account.get("current")
        status: Literal["cancelled", "expired", "free"] = "cancelled" if previous and previous.get("status") == "cancelled" else "expired" if previous else "free"
        return SubscriptionState(version=account["version"], status=status,
                                 current_plan=PlanSnapshot(**free_plan().model_dump()))

    def history(self, user_id: str, offset: int, limit: int) -> DemoHistory:
        self.household(user_id)
        events = list(reversed(self.repo.get_account(user_id)["events"]))
        return DemoHistory(events=[DemoEvent(**e) for e in events[offset:offset+limit]],
                           total=len(events), offset=offset, limit=limit)

    def _replay(self, account: dict[str, Any], data: DemoAction, kind: str, plan_code: str | None = None) -> DemoReceipt | None:
        event = next((e for e in account["events"] if e["request_id"] == str(data.request_id)), None)
        if event is None:
            return None
        if (event["kind"] != kind or (plan_code is not None and event["plan"]["code"] != plan_code)
                or (isinstance(data, DemoActivation) and event["plan"]["version"] != data.expected_plan_version)):
            raise self.conflict("This request ID was already used for a different action. Start a new request")
        return DemoReceipt(event=DemoEvent(**event), state=self._state(account), replayed=True)

    def _prepare(self, user_id: str, data: DemoAction, kind: str, code: str | None = None) -> tuple[dict[str, Any], DemoReceipt | None]:
        if payment_mode() is not None:
            raise self.conflict("Demo plan changes are disabled while PayMongo checkout is enabled")
        self.household(user_id, require_active=True)
        account = self.repo.get_account(user_id)
        replay = self._replay(account, data, kind, code)
        if replay:
            return account, replay
        if data.expected_version != account["version"]:
            raise self.conflict("The subscription changed. Reload it before confirming")
        if len(account["events"]) >= MAX_DEMO_EVENTS:
            raise self.conflict("This demo ledger is full. Export its history and contact the team before continuing")
        return account, None

    def _commit(self, actor: User, user_id: str, data: DemoAction, event: dict[str, Any], current: dict[str, Any]) -> DemoReceipt:
        event.update(actor_id=actor.id, actor_role=actor.role.value)
        self.repo.ensure_account(user_id)
        saved = self.repo.append_event(user_id, data.expected_version, event, current)
        account = self.repo.get_account(user_id)
        if not saved:
            replay = self._replay(account, data, event["kind"], event["plan"]["code"] if event["kind"] == "activation" else None)
            if replay:
                return replay
            raise self.conflict("The subscription changed. Reload it before confirming")
        return DemoReceipt(event=DemoEvent(**event), state=self._state(account), replayed=False)

    def activate(self, actor: User, user_id: str, data: DemoActivation) -> DemoReceipt:
        if actor.id != user_id and actor.role != UserRole.ADMIN:
            raise HTTPException(404, "Household not found")
        account, replay = self._prepare(user_id, data, "activation", data.plan_code)
        if replay:
            return replay
        current_plan = active_current(account, self.clock())
        if config.DEMO_PLAN_LIMITS_ENABLED:
            approved = approved_plan(data.plan_code)
            plan = approved.model_dump() if approved and approved.code != "free" else None
            if current_plan and current_plan["plan"]["code"] == data.plan_code:
                raise self.conflict("This demo plan is already active")
        else:
            if current_plan:
                raise self.conflict("A demo subscription is active. Cancel it before changing plans; no prorated refund is simulated")
            plan = self.repo.get_plan(data.plan_code)
        if not plan or not plan.get("is_published"):
            raise HTTPException(404, "Published demo plan not found")
        if plan["version"] != data.expected_plan_version:
            raise self.conflict("The plan or its price changed. Review the latest plan before confirming")
        snapshot = PlanSnapshot(**plan).model_dump()
        now = utc(self.clock())
        event = dict(request_id=str(data.request_id), kind="activation", subscription_id=str(uuid4()),
                     plan=snapshot, amount_centavos=snapshot["monthly_price_centavos"], created_at=now,
                     period_start=now, period_end=next_billing_date(now), demo_only=True)
        current = {key: event[key] for key in ("subscription_id", "plan", "period_start", "period_end")}
        current["status"] = "active"
        return self._commit(actor, user_id, data, event, current)

    def cancel(self, actor: User, user_id: str, data: DemoAction) -> DemoReceipt:
        if actor.id != user_id and actor.role != UserRole.ADMIN:
            raise HTTPException(404, "Household not found")
        account, replay = self._prepare(user_id, data, "cancellation")
        if replay:
            return replay
        current = active_current(account, self.clock())
        if not current:
            raise self.conflict("There is no active demo subscription to cancel")
        event = dict(request_id=str(data.request_id), kind="cancellation", subscription_id=current["subscription_id"],
                     plan=current["plan"], amount_centavos=0, created_at=utc(self.clock()),
                     period_start=current["period_start"], period_end=current["period_end"], demo_only=True)
        cancelled = dict(current, status="cancelled")
        return self._commit(actor, user_id, data, event, cancelled)
