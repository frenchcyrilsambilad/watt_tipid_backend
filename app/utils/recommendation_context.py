"""Select eligible bill evidence and fingerprint all recommendation inputs."""

import hashlib
import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from app.core.config import DEFAULT_RATE
from app.database.models import ApplianceInDB, BillInDB
from app.schemas.recommendation_basis import RecommendationBasis, RecommendationBillBasis
from app.utils.energy_calc import calculate_appliance_kwh
from app.utils.household_snapshot import generate_household_snapshot_version
from app.utils.bill_period import bill_period_days

PH_TIME = timezone(timedelta(hours=8))


def bill_basis(bill: BillInDB) -> RecommendationBillBasis | None:
    try:
        days = bill_period_days(bill.billing_period_start, bill.billing_period_end, bill.billing_days)
        if not 1 <= days <= 63 or not math.isfinite(bill.kwh) or bill.kwh <= 0:
            return None
        if not math.isfinite(bill.amount_due_php) or bill.amount_due_php < 0:
            return None
        kwh, amount = Decimal(str(bill.kwh)), Decimal(str(bill.amount_due_php))
        return RecommendationBillBasis(
            id=bill.id, provider=bill.provider, billing_month=bill.billing_month,
            billing_period_start=bill.billing_period_start, billing_period_end=bill.billing_period_end,
            period_days=days, kwh=bill.kwh, amount_due_php=bill.amount_due_php,
            effective_total_price_php_kwh=float(amount / kwh),
            normalized_30_day_kwh=float(kwh * 30 / days),
            normalized_30_day_amount_php=float(amount * 30 / days),
        )
    except (ValueError, ArithmeticError):
        return None


def build_basis(appliances: list[ApplianceInDB], rate: float | None,
                bills: list[BillInDB], now: datetime) -> RecommendationBasis:
    active = [a for a in appliances if a.is_active]
    valid_rate = isinstance(rate, (int, float)) and math.isfinite(rate) and rate >= 0
    chosen_rate = float(rate) if valid_rate and rate is not None else DEFAULT_RATE
    today = now.astimezone(PH_TIME).date().isoformat()
    selected = None
    for bill in sorted(bills, key=lambda b: (b.billing_period_end, b.id), reverse=True):
        if bill.billing_period_end <= today and (selected := bill_basis(bill)) is not None:
            break
    total_kwh = sum(calculate_appliance_kwh(a.wattage_watts, a.daily_usage_hours, a.quantity) for a in active)
    return RecommendationBasis(
        electricity_rate_php_kwh=chosen_rate,
        rate_source="household_settings" if valid_rate else "default",
        appliance_fingerprint=hashlib.sha256(generate_household_snapshot_version(active).encode()).hexdigest(),
        projected_monthly_kwh=total_kwh, projected_monthly_cost_php=total_kwh * chosen_rate,
        bill=selected,
    )


def basis_version(basis: RecommendationBasis) -> str:
    # No timestamps, array order, due dates, contact details or floating display rounding.
    payload = basis.model_dump(exclude={"explanation"})
    return "tips-v2:" + hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def changed_reasons(previous: RecommendationBasis | None, current: RecommendationBasis) -> list[str]:
    if previous is None:
        return ["legacy_context_unknown"]
    reasons = []
    if previous.appliance_fingerprint != current.appliance_fingerprint:
        reasons.append("appliances_changed")
    if (previous.electricity_rate_php_kwh, previous.rate_source) != (current.electricity_rate_php_kwh, current.rate_source):
        reasons.append("rate_changed")
    if previous.bill != current.bill:
        reasons.append("bill_changed")
    return reasons
