"""
Admin reports: household energy, account growth, appliances and AI saving-tip activity
"""

import csv
import io
from math import fsum
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from app.core import config

from app.constants.appliance import APPLIANCE_CATEGORIES
from app.database.models import AnalysisSessionStatus
from app.repositories.report import ReportRepository
from app.schemas.report import (
    ReportColumn,
    ReportOptions,
    ReportResponse,
    ReportType,
    ReportTypeInfo,
    ReportValue,
)
from app.utils.energy_calc import calculate_appliance_kwh
from app.utils.ph_time import next_month, ph_month_start, to_ph_month
from app.schemas.subscription import free_plan
from app.services.subscription_service import active_current, effective_plan, utc

MAX_MONTHS = 24

Records = List[Dict[str, Any]]
Rows = List[Dict[str, ReportValue]]
BuiltReport = Tuple[List[ReportColumn], Rows, Dict[str, ReportValue]]

REPORTS: Dict[ReportType, ReportTypeInfo] = {
    "energy": ReportTypeInfo(
        type="energy",
        title="Household energy and bills",
        description="Monthly kWh and bill amounts households recorded. Averages are per household that recorded a bill that month.",
        uses_period=True,
    ),
    "users": ReportTypeInfo(
        type="users",
        title="New household accounts",
        description="Household accounts created each month and the running total at the end of each month.",
        uses_period=True,
    ),
    "appliances": ReportTypeInfo(
        type="appliances",
        title="Appliances by category",
        description="Households' current appliances and their estimated monthly kWh, by category. Not affected by the period.",
        uses_period=False,
    ),
    "savings": ReportTypeInfo(
        type="savings",
        title="AI saving-tip activity",
        description="Household AI analyses run each month, the tips they produced and the monthly savings those tips estimate.",
        uses_period=True,
    ),
    "subscriptions": ReportTypeInfo(
        type="subscriptions", title="Demo subscribers by plan",
        description="Current demo plan counts for household accounts in the selected location, including suspended accounts. Expired and cancelled subscriptions count as Free. Monthly run rate is a projection.",
        uses_period=False,
    ),
    "subscription_income": ReportTypeInfo(
        type="subscription_income", title="Simulated subscription sales",
        description="Simulated paid activations by Philippine month and plan for existing households in the selected location. A plan switch counts as a new activation at its recorded demo price.",
        uses_period=True,
    ),
}


def _months_between(from_month: str, to_month: str) -> List[str]:
    months = [from_month]
    while months[-1] < to_month:
        months.append(next_month(months[-1]))
    return months


def _ratio(numerator: float, denominator: float) -> float:
    return round(numerator / denominator, 2) if denominator else 0.0


class ReportService:
    """Builds admin reports from household records.

    Totals are calculated from the same records as the rows, so they always
    reconcile with the rows and the selected filters.
    """

    def __init__(self, report_repo: ReportRepository, clock: Callable[[], datetime] | None = None):
        self.repo = report_repo
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def get_options(self) -> ReportOptions:
        """Available reports and filter values"""
        return ReportOptions(
            reports=list(REPORTS.values()),
            locations=self.repo.list_locations(),
            max_months=MAX_MONTHS,
        )

    def build(
        self,
        report_type: ReportType,
        from_month: str,
        to_month: str,
        location: Optional[str],
    ) -> ReportResponse:
        """Generate one report for the selected period and location"""
        info = REPORTS[report_type]
        months: List[str] = []
        if info.uses_period:
            if from_month > to_month:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The start month must be on or before the end month",
                )
            months = _months_between(from_month, to_month)
            if len(months) > MAX_MONTHS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Choose a period of {MAX_MONTHS} months or less",
                )

        location = location.strip() if location and location.strip() else None
        households = self.repo.list_households(location)
        user_ids = [h["id"] for h in households]

        builders = {
            "energy": self._energy,
            "users": self._users,
            "appliances": self._appliances,
            "savings": self._savings,
            "subscriptions": self._subscriptions,
            "subscription_income": self._subscription_income,
        }
        columns, rows, totals = builders[report_type](households, user_ids, months)

        return ReportResponse(
            type=report_type,
            title=info.title,
            description=info.description,
            from_month=months[0] if months else None,
            to_month=months[-1] if months else None,
            location=location,
            generated_at=utc(self.clock()),
            columns=columns,
            rows=rows,
            totals=totals,
        )

    # --- Report builders ------------------------------------------------------

    def _energy(self, _households: Records, user_ids: List[str], months: List[str]) -> BuiltReport:
        records = self.repo.list_monthly_energy(user_ids, months[0], months[-1])
        by_month: Dict[str, List[dict[str, Any]]] = defaultdict(list)
        for record in records:
            by_month[record["month"]].append(record)

        rows: Rows = []
        for month in months:
            month_records = by_month.get(month, [])
            kwh = fsum(float(r["kwh"]) for r in month_records)
            bill = fsum(float(r["cost_php"]) for r in month_records)
            count = len({r["user_id"] for r in month_records})
            rows.append({
                "month": month,
                "households": count,
                "total_kwh": round(kwh, 2),
                "total_bill_php": round(bill, 2),
                "avg_kwh": _ratio(kwh, count),
                "avg_bill_php": _ratio(bill, count),
            })

        total_kwh = fsum(float(r["kwh"]) for r in records)
        total_bill = fsum(float(r["cost_php"]) for r in records)
        totals: Dict[str, ReportValue] = {
            "month": "Total",
            "households": len({r["user_id"] for r in records}),
            "total_kwh": round(total_kwh, 2),
            "total_bill_php": round(total_bill, 2),
            # Average over every household-month that has a bill
            "avg_kwh": _ratio(total_kwh, len(records)),
            "avg_bill_php": _ratio(total_bill, len(records)),
        }
        columns = [
            ReportColumn(key="month", label="Month", kind="month"),
            ReportColumn(key="households", label="Households with a bill", kind="integer"),
            ReportColumn(key="total_kwh", label="Total kWh", kind="number"),
            ReportColumn(key="total_bill_php", label="Total bills (PHP)", kind="currency"),
            ReportColumn(key="avg_kwh", label="Avg kWh per household", kind="number"),
            ReportColumn(key="avg_bill_php", label="Avg bill per household (PHP)", kind="currency"),
        ]
        return columns, rows, totals

    def _users(self, households: Records, _user_ids: List[str], months: List[str]) -> BuiltReport:
        created_months = [to_ph_month(h["created_at"]) for h in households if h.get("created_at")]
        new_by_month: Dict[str, int] = defaultdict(int)
        for month in created_months:
            new_by_month[month] += 1

        rows: Rows = []
        for month in months:
            rows.append({
                "month": month,
                "new_households": new_by_month.get(month, 0),
                "total_households": sum(1 for m in created_months if m <= month),
            })

        totals: Dict[str, ReportValue] = {
            "month": "Total",
            "new_households": sum(int(r["new_households"]) for r in rows),
            "total_households": rows[-1]["total_households"] if rows else 0,
        }
        columns = [
            ReportColumn(key="month", label="Month", kind="month"),
            ReportColumn(key="new_households", label="New household accounts", kind="integer"),
            ReportColumn(key="total_households", label="Total at end of month", kind="integer"),
        ]
        return columns, rows, totals

    def _appliances(self, _households: Records, user_ids: List[str], _months: List[str]) -> BuiltReport:
        appliances = self.repo.list_active_appliances(user_ids)
        by_category: Dict[str, List[dict[str, Any]]] = defaultdict(list)
        for appliance in appliances:
            category = appliance.get("category")
            by_category[category if category in APPLIANCE_CATEGORIES else "Other"].append(appliance)

        def kwh(items: Records) -> float:
            return fsum(
                calculate_appliance_kwh(
                    float(a["wattage_watts"]), float(a["daily_usage_hours"]), a.get("quantity", 1)
                )
                for a in items
            )

        grand_kwh = kwh(appliances)
        rows: Rows = []
        for category in APPLIANCE_CATEGORIES:
            items = by_category.get(category, [])
            if not items:
                continue
            category_kwh = kwh(items)
            rows.append({
                "category": category,
                "households": len({a["user_id"] for a in items}),
                "appliances": len(items),
                "avg_wattage": _ratio(fsum(float(a["wattage_watts"]) for a in items), len(items)),
                "monthly_kwh": round(category_kwh, 2),
                "share_percent": _ratio(category_kwh * 100, grand_kwh),
            })

        totals: Dict[str, ReportValue] = {
            "category": "Total",
            "households": len({a["user_id"] for a in appliances}),
            "appliances": len(appliances),
            "avg_wattage": _ratio(fsum(float(a["wattage_watts"]) for a in appliances), len(appliances)),
            "monthly_kwh": round(grand_kwh, 2),
            "share_percent": 100.0 if appliances else 0.0,
        }
        columns = [
            ReportColumn(key="category", label="Category", kind="text"),
            ReportColumn(key="households", label="Households", kind="integer"),
            ReportColumn(key="appliances", label="Appliances", kind="integer"),
            ReportColumn(key="avg_wattage", label="Avg wattage (W)", kind="number"),
            ReportColumn(key="monthly_kwh", label="Est. monthly kWh", kind="number"),
            ReportColumn(key="share_percent", label="Share of kWh (%)", kind="percent"),
        ]
        return columns, rows, totals

    def _savings(self, _households: Records, user_ids: List[str], months: List[str]) -> BuiltReport:
        start = ph_month_start(months[0])
        end = ph_month_start(next_month(months[-1]))
        sessions = self.repo.list_sessions(user_ids, start, end)
        tips = self.repo.list_tips(user_ids, start, end)

        sessions_by_month: Dict[str, List[dict[str, Any]]] = defaultdict(list)
        for session in sessions:
            sessions_by_month[to_ph_month(session["started_at"])].append(session)
        tips_by_month: Dict[str, List[dict[str, Any]]] = defaultdict(list)
        for tip in tips:
            tips_by_month[to_ph_month(tip["generated_at"])].append(tip)

        def savings(items: Records) -> float:
            return fsum(float(t.get("estimated_monthly_savings") or 0) for t in items)

        completed = AnalysisSessionStatus.COMPLETED.value
        failed = AnalysisSessionStatus.FAILED.value
        rows: Rows = []
        for month in months:
            month_sessions = sessions_by_month.get(month, [])
            month_tips = tips_by_month.get(month, [])
            rows.append({
                "month": month,
                "households": len({s["user_id"] for s in month_sessions}),
                "analyses_completed": sum(1 for s in month_sessions if s["status"] == completed),
                "analyses_failed": sum(1 for s in month_sessions if s["status"] == failed),
                "tips_generated": len(month_tips),
                "estimated_savings_php": round(savings(month_tips), 2),
            })

        totals: Dict[str, ReportValue] = {
            "month": "Total",
            "households": len({s["user_id"] for s in sessions}),
            "analyses_completed": sum(int(r["analyses_completed"]) for r in rows),
            "analyses_failed": sum(int(r["analyses_failed"]) for r in rows),
            "tips_generated": len(tips),
            "estimated_savings_php": round(savings(tips), 2),
        }
        columns = [
            ReportColumn(key="month", label="Month", kind="month"),
            ReportColumn(key="households", label="Households analysed", kind="integer"),
            ReportColumn(key="analyses_completed", label="Analyses completed", kind="integer"),
            ReportColumn(key="analyses_failed", label="Analyses failed", kind="integer"),
            ReportColumn(key="tips_generated", label="Tips generated", kind="integer"),
            ReportColumn(key="estimated_savings_php", label="Est. monthly savings (PHP)", kind="currency"),
        ]
        return columns, rows, totals

    # --- Export ---------------------------------------------------------------

    def _subscriptions(self, _households: Records, user_ids: List[str], _months: List[str]) -> BuiltReport:
        now = utc(self.clock())
        accounts = {a["user_id"]: a for a in self.repo.list_subscription_accounts(user_ids)}
        counts: dict[tuple[str, str, int], int] = defaultdict(int)
        for user_id in user_ids:
            account = accounts.get(user_id, {})
            current = active_current(account, now)
            if config.DEMO_PLAN_LIMITS_ENABLED:
                plan = effective_plan(account, now).model_dump()
            else:
                plan = current["plan"] if current else free_plan().model_dump()
            counts[(plan["code"], plan["name"], plan["monthly_price_centavos"])] += 1
        rows: Rows = [{"plan_code": code, "plan": name, "households": count,
                       "monthly_price_php": cents / 100, "monthly_run_rate_php": count * cents / 100}
                      for (code, name, cents), count in sorted(counts.items())]
        totals: dict[str, ReportValue] = {"plan_code": "", "plan": "Total", "households": len(user_ids),
            "monthly_price_php": "", "monthly_run_rate_php": sum(key[2] * count for key, count in counts.items()) / 100}
        columns = [ReportColumn(key="plan_code", label="Plan code", kind="text"),
            ReportColumn(key="plan", label="Plan (price snapshot)", kind="text"),
            ReportColumn(key="households", label="Households", kind="integer"),
            ReportColumn(key="monthly_price_php", label="Demo monthly price (PHP)", kind="currency"),
            ReportColumn(key="monthly_run_rate_php", label="Simulated monthly run rate (PHP)", kind="currency")]
        return columns, rows, totals

    def _subscription_income(self, _households: Records, user_ids: List[str], months: List[str]) -> BuiltReport:
        start, end = ph_month_start(months[0]), ph_month_start(next_month(months[-1]))
        cents: dict[str, int] = defaultdict(int)
        counts: dict[str, int] = defaultdict(int)
        plan_sales: dict[tuple[str, str], int] = defaultdict(int)
        plan_counts: dict[tuple[str, str], int] = defaultdict(int)
        for account in self.repo.list_subscription_accounts(user_ids, include_events=True):
            for event in account.get("events", []):
                if (event.get("demo_only") is True and event["kind"] == "activation"
                        and start <= utc(event["created_at"]) < end and event["amount_centavos"] > 0):
                    month = to_ph_month(event["created_at"])
                    cents[month] += event["amount_centavos"]
                    counts[month] += 1
                    code = event["plan"]["code"]
                    bucket = code if code in {"standard", "premium"} else "other"
                    plan_sales[(month, bucket)] += event["amount_centavos"]
                    plan_counts[(month, bucket)] += 1
        rows: Rows = [{"month": month, "simulated_payments": counts[month],
                       "simulated_income_php": cents[month] / 100, "real_income_php": 0} for month in months]
        totals: dict[str, ReportValue] = {"month": "Total", "simulated_payments": sum(counts.values()),
                                        "simulated_income_php": sum(cents.values()) / 100, "real_income_php": 0}
        breakdown_columns: list[ReportColumn] = []
        for code, name in (("standard", "Standard"), ("premium", "Premium"), ("other", "Earlier demo plans")):
            sales_key = f"{code}_sales_php"
            count_key = f"{code}_activations"
            for month, row in zip(months, rows):
                row[sales_key] = plan_sales[(month, code)] / 100
                row[count_key] = plan_counts[(month, code)]
            totals[sales_key] = sum(plan_sales[(month, code)] for month in months) / 100
            totals[count_key] = sum(plan_counts[(month, code)] for month in months)
            if code != "other" or totals[count_key]:
                breakdown_columns.extend([
                    ReportColumn(key=count_key, label=f"{name} activations", kind="integer"),
                    ReportColumn(key=sales_key, label=f"{name} sales (PHP)", kind="currency"),
                ])
        columns = [ReportColumn(key="month", label="Philippine month", kind="month"),
            ReportColumn(key="simulated_payments", label="Total activations", kind="integer"),
            ReportColumn(key="simulated_income_php", label="Total simulated sales (PHP)", kind="currency"),
            *breakdown_columns,
            ReportColumn(key="real_income_php", label="Real payments received (PHP)", kind="currency")]
        return columns, rows, totals

    @staticmethod
    def to_csv(report: ReportResponse) -> str:
        """The report as CSV: the same headers, rows and totals shown on screen"""
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([column.label for column in report.columns])
        for row in [*report.rows, report.totals]:
            # Configurable plan names are untrusted spreadsheet text.
            values = [row.get(column.key, "") for column in report.columns]
            writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value for value in values])
        return buffer.getvalue()

    @staticmethod
    def export_filename(report: ReportResponse) -> str:
        """A descriptive file name, e.g. watttipid-energy-2026-05-to-2026-10.csv"""
        parts = ["watttipid", report.type]
        if report.from_month and report.to_month:
            parts.append(f"{report.from_month}-to-{report.to_month}")
        if report.location:
            parts.append("".join(c if c.isalnum() else "-" for c in report.location).strip("-").lower())
        return "-".join(parts) + ".csv"
