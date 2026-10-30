"""
Tests for admin reports and analytics
"""

# pylint: disable=wrong-import-position

import csv
import io
from datetime import date, datetime
from unittest.mock import MagicMock, AsyncMock
from fastapi.testclient import TestClient

# Mock redis_client and MongoClient before application imports to avoid network connections in CI
import pytest
import pymongo
import app.database.redis

_original_mongo_client = pymongo.MongoClient
pymongo.MongoClient = MagicMock()

if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1
app.database.redis.redis_client.expire.return_value = True

from app.main import app
import app.routers.admin_reports as reports_router
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import get_report_repository
from app.schemas.auth import User
from app.database.models import UserRole
from app.utils.ph_time import PH_TIMEZONE

mock_repo = MagicMock()

admin_user = User(
    id="admin-uuid",
    email="admin@watttipid.ph",
    first_name="Ana",
    last_name="Reyes",
    is_active=True,
    role=UserRole.ADMIN,
    barangay_city="Cebu City",
    created_at=datetime(2026, 1, 1),
)
household_user = admin_user.model_copy(update={"id": "h-1", "role": UserRole.USER})
current_user_holder = {"user": admin_user}

HOUSEHOLDS = [
    {"id": "h-1", "created_at": datetime(2026, 7, 10), "is_active": True},
    {"id": "h-2", "created_at": datetime(2026, 8, 5), "is_active": True},
    # 17:00 UTC on Sep 30 is already Oct 1 in the Philippines
    {"id": "h-3", "created_at": datetime(2026, 9, 30, 17, 0), "is_active": False},
]

PERIOD = "from_month=2026-08&to_month=2026-10"


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


@pytest.fixture(autouse=True)
def setup_overrides(monkeypatch):
    """Set overrides, pin today's date and reset mocks before each test"""
    app.dependency_overrides[get_report_repository] = lambda: mock_repo
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = admin_user
    monkeypatch.setattr(reports_router, "today_in_ph", lambda: date(2026, 10, 21))
    mock_repo.reset_mock(return_value=True, side_effect=True)
    mock_repo.list_households.return_value = HOUSEHOLDS
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


def by_month(report: dict) -> dict:
    """Rows keyed by month"""
    return {row["month"]: row for row in report["rows"]}


# --- Access and validation --------------------------------------------------


def test_household_cannot_view_or_export_reports():
    """Reports are admin-only"""
    current_user_holder["user"] = household_user

    assert client.get("/admin/reports/options").status_code == 403
    assert client.get(f"/admin/reports/energy?{PERIOD}").status_code == 403
    assert client.get(f"/admin/reports/energy/export?{PERIOD}").status_code == 403
    mock_repo.list_households.assert_not_called()


@pytest.mark.parametrize(
    "query, expected",
    [
        ("from_month=2026-10&to_month=2026-08", 400),
        ("from_month=2024-01&to_month=2026-10", 400),
        ("from_month=2026-13&to_month=2026-10", 422),
    ],
)
def test_invalid_periods_are_rejected(query, expected):
    """Start after end, more than 24 months, or a malformed month"""
    assert client.get(f"/admin/reports/energy?{query}").status_code == expected


def test_unknown_report_type_is_rejected():
    """Only defined reports exist"""
    assert client.get(f"/admin/reports/recipes?{PERIOD}").status_code == 422


def test_default_period_is_last_six_months():
    """Without dates, a report covers the six months ending this month"""
    mock_repo.list_monthly_energy.return_value = []

    report = client.get("/admin/reports/energy").json()

    assert report["from_month"] == "2026-05"
    assert report["to_month"] == "2026-10"
    assert len(report["rows"]) == 6


def test_options_list_reports_and_locations():
    """The filter panel gets every report and the households' locations"""
    mock_repo.list_locations.return_value = ["Cebu City", "Mandaue City"]

    options = client.get("/admin/reports/options").json()

    assert [r["type"] for r in options["reports"]] == ["energy", "users", "appliances", "savings", "subscriptions", "subscription_income"]
    assert options["locations"] == ["Cebu City", "Mandaue City"]
    assert options["max_months"] == 24


# --- Energy -----------------------------------------------------------------


def test_energy_report_rows_and_totals_reconcile():
    """Each month sums its bills; totals equal the sum of the rows"""
    mock_repo.list_monthly_energy.return_value = [
        {"user_id": "h-1", "month": "2026-08", "kwh": 180, "cost_php": 2250},
        {"user_id": "h-2", "month": "2026-08", "kwh": 220, "cost_php": 2750},
        {"user_id": "h-1", "month": "2026-09", "kwh": 200, "cost_php": 2500},
    ]

    report = client.get(f"/admin/reports/energy?{PERIOD}&location=Cebu%20City").json()

    rows = by_month(report)
    assert rows["2026-08"] == {
        "month": "2026-08",
        "households": 2,
        "total_kwh": 400,
        "total_bill_php": 5000,
        "avg_kwh": 200,
        "avg_bill_php": 2500,
    }
    assert rows["2026-10"]["households"] == 0
    assert rows["2026-10"]["avg_kwh"] == 0
    totals = report["totals"]
    assert totals["total_kwh"] == sum(r["total_kwh"] for r in report["rows"]) == 600
    assert totals["total_bill_php"] == sum(r["total_bill_php"] for r in report["rows"]) == 7500
    assert totals["households"] == 2
    assert totals["avg_kwh"] == 200
    assert report["location"] == "Cebu City"
    mock_repo.list_households.assert_called_once_with("Cebu City")
    mock_repo.list_monthly_energy.assert_called_once_with(["h-1", "h-2", "h-3"], "2026-08", "2026-10")


# --- Users ------------------------------------------------------------------


def test_users_report_counts_in_philippine_months():
    """New accounts are counted in the Philippine month they were created"""
    report = client.get(f"/admin/reports/users?{PERIOD}").json()

    rows = by_month(report)
    assert rows["2026-08"] == {"month": "2026-08", "new_households": 1, "total_households": 2}
    assert rows["2026-09"]["new_households"] == 0
    assert rows["2026-10"] == {"month": "2026-10", "new_households": 1, "total_households": 3}
    assert report["totals"]["new_households"] == 2
    assert report["totals"]["total_households"] == 3


# --- Appliances -------------------------------------------------------------


def test_appliance_report_groups_by_category():
    """Current appliances grouped by category; shares add up to 100%"""
    mock_repo.list_active_appliances.return_value = [
        {"user_id": "h-1", "category": "Cooling", "wattage_watts": 1000, "daily_usage_hours": 8},
        {"user_id": "h-2", "category": "Cooling", "wattage_watts": 500, "daily_usage_hours": 8},
        {"user_id": "h-2", "category": "Garage", "wattage_watts": 100, "daily_usage_hours": 10},
    ]

    report = client.get(f"/admin/reports/appliances?{PERIOD}").json()

    rows = {row["category"]: row for row in report["rows"]}
    assert rows["Cooling"] == {
        "category": "Cooling",
        "households": 2,
        "appliances": 2,
        "avg_wattage": 750,
        "monthly_kwh": 360,
        "share_percent": 92.31,
    }
    assert rows["Other"]["appliances"] == 1
    assert report["totals"]["monthly_kwh"] == 390
    assert report["totals"]["households"] == 2
    assert report["from_month"] is None
    assert round(sum(r["share_percent"] for r in report["rows"])) == 100


# --- Savings ----------------------------------------------------------------


def test_savings_report_counts_analyses_and_tips():
    """Analyses and tips are grouped by Philippine month within the period"""
    mock_repo.list_sessions.return_value = [
        {"user_id": "h-1", "status": "COMPLETED", "started_at": datetime(2026, 8, 3)},
        {"user_id": "h-1", "status": "FAILED", "started_at": datetime(2026, 8, 20)},
        {"user_id": "h-2", "status": "COMPLETED", "started_at": datetime(2026, 9, 9)},
    ]
    mock_repo.list_tips.return_value = [
        {"generated_at": datetime(2026, 8, 3), "estimated_monthly_savings": 150.5},
        {"generated_at": datetime(2026, 8, 3), "estimated_monthly_savings": None},
        {"generated_at": datetime(2026, 9, 9), "estimated_monthly_savings": 99.5},
    ]

    report = client.get(f"/admin/reports/savings?{PERIOD}").json()

    rows = by_month(report)
    assert rows["2026-08"] == {
        "month": "2026-08",
        "households": 1,
        "analyses_completed": 1,
        "analyses_failed": 1,
        "tips_generated": 2,
        "estimated_savings_php": 150.5,
    }
    assert report["totals"]["estimated_savings_php"] == 250
    assert report["totals"]["households"] == 2
    _, start, end = mock_repo.list_sessions.call_args.args
    assert start == datetime(2026, 8, 1, tzinfo=PH_TIMEZONE)
    assert end == datetime(2026, 11, 1, tzinfo=PH_TIMEZONE)


# --- Export -----------------------------------------------------------------


def test_csv_export_matches_report():
    """The CSV has the on-screen headers, every row, and the totals row"""
    mock_repo.list_monthly_energy.return_value = [
        {"user_id": "h-1", "month": "2026-09", "kwh": 200.5, "cost_php": 2506.25},
    ]
    report = client.get(f"/admin/reports/energy?{PERIOD}").json()

    response = client.get(f"/admin/reports/energy/export?{PERIOD}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert (
        'filename="watttipid-energy-2026-08-to-2026-10.csv"'
        in response.headers["content-disposition"]
    )
    assert response.text.startswith("﻿")
    lines = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
    assert lines[0] == [c["label"] for c in report["columns"]]
    assert len(lines) == len(report["rows"]) + 2
    september = next(line for line in lines if line[0] == "2026-09")
    assert september == ["2026-09", "1", "200.5", "2506.25", "200.5", "2506.25"]
    assert lines[-1][0] == "Total"
    assert lines[-1][2] == str(report["totals"]["total_kwh"])
