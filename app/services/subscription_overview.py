"""Admin view of who is on which plan right now and what confirmed payments brought in."""

from datetime import datetime, time, timedelta, timezone
from typing import Any

from app.database.models import UserRole
from app.repositories.checkout import CheckoutRepository
from app.repositories.subscription import restore_utc
from app.repositories.user import UserRepository
from app.schemas.checkout import CurrentPlan, PaymentTotals, SubscriptionOverview
from app.schemas.subscription import PaymentMode, approved_free_plan
from app.utils.ph_time import PH_TIMEZONE

EXPIRING_DAYS = 7


def _days_left(period_end: datetime, now: datetime) -> int:
    # A partial day counts as one day, matching the subscriber report.
    return max(0, -(-int((period_end - now).total_seconds()) // 86400))


def _active_paid(repo: CheckoutRepository, mode: PaymentMode, now: datetime,
                 user_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Each household's paid entitlement that is active at `now`, by user id."""
    query: dict[str, Any] = {
        f"paid.{mode}.status": "active",
        f"paid.{mode}.period_start": {"$lte": now},
        f"paid.{mode}.period_end": {"$gt": now},
    }
    if user_ids is not None:
        query["user_id"] = {"$in": user_ids}
    docs = repo.subscriptions.accounts.find(query, {"_id": 0, "user_id": 1, f"paid.{mode}": 1})
    return {doc["user_id"]: restore_utc(doc["paid"][mode]) for doc in docs}


def _totals(repo: CheckoutRepository, mode: PaymentMode, since: datetime | None) -> PaymentTotals:
    match: dict[str, Any] = {"mode": mode, "status": "succeeded"}
    if since is not None:
        match["paid_at"] = {"$gte": since}
    rows = list(repo.orders.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "payments": {"$sum": 1}, "amount": {"$sum": "$amount_centavos"}}},
    ]))
    payments = rows[0]["payments"] if rows else 0
    amount = rows[0]["amount"] if rows else 0
    return PaymentTotals(payments=payments, amount_centavos=amount,
                         revenue_centavos=amount if mode == "live" else 0)


def subscription_overview(repo: CheckoutRepository, users: UserRepository, mode: PaymentMode,
                          now: datetime | None = None) -> SubscriptionOverview:
    now = now or datetime.now(timezone.utc)
    households = users.count_users(users.build_admin_filter(role=UserRole.USER.value))
    active = _active_paid(repo, mode, now)
    standard = sum(1 for item in active.values() if item["plan"]["code"] == "standard")
    premium = sum(1 for item in active.values() if item["plan"]["code"] == "premium")
    expiring = sum(1 for item in active.values() if item["period_end"] <= now + timedelta(days=EXPIRING_DAYS))
    local_today = now.astimezone(PH_TIMEZONE).date()
    month_start = datetime.combine(local_today.replace(day=1), time.min, PH_TIMEZONE)
    return SubscriptionOverview(
        mode=mode, generated_at=now, households=households,
        by_plan={"free": max(0, households - len(active)), "standard": standard, "premium": premium},
        paying_subscribers=len(active), expiring_within_7_days=expiring,
        month_start=month_start.date(), this_month=_totals(repo, mode, month_start),
        all_time=_totals(repo, mode, None),
    )


def current_plans(repo: CheckoutRepository, mode: PaymentMode, user_ids: list[str],
                  now: datetime | None = None) -> list[CurrentPlan]:
    now = now or datetime.now(timezone.utc)
    active = _active_paid(repo, mode, now, user_ids)
    free = approved_free_plan()
    result = []
    for user_id in user_ids:
        item = active.get(user_id)
        if item:
            result.append(CurrentPlan(
                user_id=user_id, plan_code=item["plan"]["code"], plan_name=item["plan"]["name"],
                period_end=item["period_end"], days_remaining=_days_left(item["period_end"], now),
            ))
        else:
            result.append(CurrentPlan(user_id=user_id, plan_code=free.code, plan_name=free.name))
    return result
