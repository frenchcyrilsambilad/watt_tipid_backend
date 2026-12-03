"""Subscriber counts and receipts over an inclusive Philippine date range."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import HTTPException

from app.repositories.checkout import CheckoutRepository
from app.repositories.user import UserRepository
from app.schemas.checkout import SubscriberPayment, SubscriberReport, SubscriberRow
from app.schemas.subscription import PaidPlanCode, PaymentMode
from app.services.subscription_service import active_current, utc
from app.utils.ph_time import PH_TIMEZONE


def subscriber_report(
    repo: CheckoutRepository, users: UserRepository, mode: PaymentMode,
    from_date: date | None, to_date: date | None, plan: PaidPlanCode | None,
    now: datetime | None = None,
) -> SubscriberReport:
    generated_at = now or datetime.now(timezone.utc)
    today = generated_at.astimezone(PH_TIMEZONE).date()
    through = to_date or today
    start = from_date or through.replace(day=1)
    if start > through or through - start > timedelta(days=730) or through == date.max or start.year < 2000:
        raise HTTPException(400, "Select a valid date range of at most 731 days")
    after = datetime.combine(start, time.min, PH_TIMEZONE)
    before = datetime.combine(through + timedelta(days=1), time.min, PH_TIMEZONE)
    orders = repo.confirmed_payments(mode, after, before, plan)
    by_user: dict[str, list[SubscriberPayment]] = {}
    latest = {}
    for order in orders:
        user_id = order["user_id"]
        latest[user_id] = order
        by_user.setdefault(user_id, []).append(SubscriberPayment(
            checkout_id=order["_id"], provider_payment_id=order["provider_payment_id"],
            plan_code=order["plan"]["code"], amount_centavos=order["amount_centavos"], paid_at=order["paid_at"],
            payment_method=order.get("payment_method"),
        ))
    profiles = users.subscriber_profiles(list(by_user))
    entitlements = repo.subscriptions.paid_states(list(by_user), mode)
    counts: dict[PaidPlanCode, int] = {"standard": 0, "premium": 0}
    rows = []
    for user_id, payments in by_user.items():
        last = latest[user_id]
        code = last["plan"]["code"]
        counts[code] += 1
        profile = profiles.get(user_id)
        entitlement = active_current({"current": entitlements.get(user_id)}, generated_at)
        status: Literal["active", "expired", "changed_plan", "suspended", "closed"]
        if profile is None:
            status = "closed"
        elif not profile.get("is_active", True):
            status = "suspended"
        elif not entitlement:
            status = "expired"
        elif entitlement["plan"]["code"] != code:
            status = "changed_plan"
        else:
            status = "active"
        access_ends_at = utc(entitlement["period_end"]) if entitlement else None
        # Whole days of paid access left; a partial day counts as one day.
        days_remaining = (
            -(-int((access_ends_at - utc(generated_at)).total_seconds()) // 86400) if access_ends_at else 0
        )
        name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip() if profile else ""
        rows.append(SubscriberRow(
            user_id=user_id, subscriber_name=name or last["subscriber_name"], plan_code=code,
            plan_name=last["plan"]["name"], status=status,
            amount_paid_centavos=sum(payment.amount_centavos for payment in payments),
            months_paid=len(payments), access_ends_at=access_ends_at, days_remaining=days_remaining,
            payments=payments,
        ))
    rows.sort(key=lambda row: (row.subscriber_name.casefold(), row.user_id))
    total = sum(row.amount_paid_centavos for row in rows)
    return SubscriberReport(
        mode=mode, plan=plan, generated_at=generated_at, from_date=start, to_date=through,
        subscriber_count=len(rows), counts_by_plan=counts,
        revenue_centavos=total if mode == "live" else 0,
        test_volume_centavos=total if mode == "test" else 0, rows=rows,
    )
