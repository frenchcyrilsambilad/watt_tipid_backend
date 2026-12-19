"""
Energy calculations utility module
"""

import math
from typing import List, Dict, Any
from app.schemas.energy import ApplianceResponse

# The exponential decay constant used for mapping total monthly kWh to a 0-100 score.
# This value was derived to match the figma mockup where a monthly consumption of
# 517 kWh yields a score of exactly 45.
#
# Derivation:
#   Score(x) = 100 * exp(-k * x)
#   45 = 100 * exp(-k * 517)
#   0.45 = exp(-k * 517)
#   ln(0.45) = -k * 517
#   k = -ln(0.45) / 517
#   k ≈ 0.798507 / 517
#   k ≈ 0.0015445 (rounded to 0.00154)
# TODO: move to config.py
SCORE_DECAY_RATE = 0.00154
DEFAULT_ESTIMATION_DAYS = 30
# Share of the "on" hours that the appliance actually draws its rated watts.
# Compressor appliances (refrigerators, aircons) cycle on and off, so they use
# less than rated watts x hours. 100 means "runs at full power the whole time".
DEFAULT_DUTY_CYCLE_PERCENT = 100
# Days per week the appliance is used. 7 means every day.
DEFAULT_DAYS_PER_WEEK = 7


def usage_factor(
    duty_cycle_percent: float | None = DEFAULT_DUTY_CYCLE_PERCENT,
    days_per_week: float | None = DEFAULT_DAYS_PER_WEEK,
) -> float:
    """Fraction of rated energy actually used: duty cycle x share of days used."""
    duty = DEFAULT_DUTY_CYCLE_PERCENT if duty_cycle_percent is None else duty_cycle_percent
    days = DEFAULT_DAYS_PER_WEEK if days_per_week is None else days_per_week
    return (duty / 100.0) * (days / 7.0)


def calculate_appliance_kwh(
    wattage_watts: float,
    daily_usage_hours: float,
    quantity: int = 1,
    usage_days: float = DEFAULT_ESTIMATION_DAYS,
    duty_cycle_percent: float | None = DEFAULT_DUTY_CYCLE_PERCENT,
    days_per_week: float | None = DEFAULT_DAYS_PER_WEEK,
) -> float:
    """
    Calculate the monthly kWh of an appliance with full precision.
    Formula: watts / 1000 * quantity * hours per unit per day * usage days
             * duty cycle % / 100 * days used per week / 7.
    Monthly projections assume 30 days; callers can calculate another period.
    The defaults (100% duty cycle, 7 days a week) give the plain rated estimate.
    Keep full precision until the response/display boundary.
    """
    return (
        wattage_watts * daily_usage_hours * quantity * usage_days
        * usage_factor(duty_cycle_percent, days_per_week)
    ) / 1000.0


def appliance_monthly_kwh(appliance: Any) -> float:
    """Monthly kWh for an appliance model or a raw Mongo document (dict)."""
    get = appliance.get if isinstance(appliance, dict) else (lambda k, d=None: getattr(appliance, k, d))
    return calculate_appliance_kwh(
        float(get("wattage_watts")),
        float(get("daily_usage_hours")),
        get("quantity", 1) or 1,
        duty_cycle_percent=get("duty_cycle_percent", DEFAULT_DUTY_CYCLE_PERCENT),
        days_per_week=get("days_per_week", DEFAULT_DAYS_PER_WEEK),
    )


def calculate_saving_score(total_kwh: float) -> float:
    """
    Calculate the energy saving score (0-100) using exponential decay.
    Formula: max(5.0, min(100.0, 100.0 * exp(-SCORE_DECAY_RATE * total_kwh)))
    """
    if total_kwh <= 0:
        return 100.0
    val = 100.0 * math.exp(-SCORE_DECAY_RATE * total_kwh)
    return max(5.0, min(100.0, val))


def map_score_status(score: float) -> str:
    """
    Maps energy saving score to descriptive status tags
    """
    if score >= 80.0:
        return "Excellent"
    if score >= 65.0:
        return "Good"
    if score >= 50.0:
        return "Fair"
    return "Needs Work"


def calculate_category_shares(
    appliances: List[ApplianceResponse],
) -> List[Dict[str, Any]]:
    """
    Calculate the energy share of each appliance category.
    Returns list of dicts with category, kwh, and percentage share.
    """
    shares: Dict[str, float] = {}
    total_kwh = 0.0

    for app in appliances:
        kwh = appliance_monthly_kwh(app)
        category = app.category

        shares[category] = shares.get(category, 0.0) + kwh
        total_kwh += kwh

    result: List[Dict[str, Any]] = []
    for cat, kwh in shares.items():
        percentage = (kwh / total_kwh * 100.0) if total_kwh > 0 else 0.0
        result.append(
            {
                "category": cat,
                "kwh": round(kwh, 2),
                "percentage": round(percentage, 1),
            }
        )

    # Sort by kwh usage descending
    result.sort(key=lambda x: x["kwh"], reverse=True)
    return result
