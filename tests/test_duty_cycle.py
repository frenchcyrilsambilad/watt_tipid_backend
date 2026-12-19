"""Running share (duty cycle) and days-per-week: contract, persistence and calculations.

Compressor appliances (refrigerators, aircons) cycle on and off, and some appliances
are not used every day, so households can lower the share of rated energy counted.
MongoDB operations run against disposable in-memory collections, never Atlas.
"""

# pylint: disable=wrong-import-position,unused-import,redefined-outer-name
import asyncio

import pytest

from tests.test_appliance_quantity import (  # reuses the in-memory app setup and fixture
    BASE,
    appliance,
    client,
    saving_service,
    storage,
)
from app.database.models import UserInDB, UserSettings
from app.repositories.report import ReportRepository
from app.schemas.saving_tip import AISavingTipItem, ApplianceEvaluationItem
from app.services.report_service import ReportService
from app.services.saving_tip_service import HouseholdAnalysisContext
from app.utils.energy_calc import appliance_monthly_kwh, calculate_appliance_kwh, usage_factor
from app.utils.household_snapshot import generate_household_snapshot_version

FRIDGE = dict(name="Refrigerator", category="Kitchen", wattage_watts=150, daily_usage_hours=24)


@pytest.mark.parametrize("duty,days,expected", [
    (100, 7, 108.0),          # plain rated estimate is unchanged
    (40, 7, 43.2),            # refrigerator compressor runs ~40% of the time
    (100, 5, 108.0 * 5 / 7),  # used 5 days a week
    (50, 2, 108.0 * 0.5 * 2 / 7),
])
def test_calculation_applies_running_share_and_days(duty, days, expected):
    assert calculate_appliance_kwh(150, 24, duty_cycle_percent=duty, days_per_week=days) == pytest.approx(expected)


def test_missing_values_mean_full_power_every_day():
    assert usage_factor(None, None) == 1.0
    assert appliance_monthly_kwh({"wattage_watts": 60, "daily_usage_hours": 8}) == pytest.approx(14.4)


def test_create_persists_running_share_and_days(storage):
    response = client.post("/energy/appliances", json=FRIDGE | {"duty_cycle_percent": 40, "days_per_week": 7})
    assert response.status_code == 201
    data = response.json()
    assert (data["duty_cycle_percent"], data["days_per_week"]) == (40, 7)
    assert data["monthly_kwh"] == pytest.approx(43.2)
    saved = storage.appliances.find_one({"id": data["id"]})
    assert (saved["duty_cycle_percent"], saved["days_per_week"]) == (40, 7)
    assert client.get("/energy/appliances").json()[0]["monthly_kwh"] == pytest.approx(43.2)


def test_old_clients_and_legacy_documents_default_without_rewriting(storage):
    doc = appliance().model_dump()
    doc.pop("duty_cycle_percent")
    doc.pop("days_per_week")
    storage.appliances.insert_one(doc)
    data = client.get("/energy/appliances").json()[0]
    assert (data["duty_cycle_percent"], data["days_per_week"]) == (100, 7)
    assert data["monthly_kwh"] == 14.4
    assert "duty_cycle_percent" not in storage.appliances.find_one({"id": "fan"})
    created = client.post("/energy/appliances", json=BASE)  # old frontend sends neither field
    assert created.status_code == 201
    assert created.json()["monthly_kwh"] == 14.4


@pytest.mark.parametrize("field,value", [
    ("duty_cycle_percent", 0), ("duty_cycle_percent", 101), ("duty_cycle_percent", -5),
    ("days_per_week", 0), ("days_per_week", 8),
])
@pytest.mark.parametrize("method,path", [("POST", "/energy/appliances"), ("PUT", "/energy/appliances/fan")])
def test_out_of_range_values_are_rejected(storage, field, value, method, path):
    storage.appliances.insert_one(appliance().model_dump())
    payload = (BASE if method == "POST" else {}) | {field: value}
    response = client.request(method, path, json=payload)
    assert response.status_code == 422
    assert storage.appliances.count_documents({}) == 1


def test_update_changes_estimate_and_omitting_keeps_saved_values(storage):
    storage.appliances.insert_one(appliance(duty_cycle_percent=60, days_per_week=5).model_dump())
    kept = client.put("/energy/appliances/fan", json={"name": "Bedroom fans"}).json()
    assert (kept["duty_cycle_percent"], kept["days_per_week"]) == (60, 5)
    changed = client.put("/energy/appliances/fan", json={"duty_cycle_percent": 100, "days_per_week": 7}).json()
    assert changed["monthly_kwh"] == pytest.approx(14.4)


def test_defaults_keep_stored_snapshots_and_changes_invalidate_them():
    legacy_version = "fan:Fans:Cooling:60.0:8.0:True"
    assert generate_household_snapshot_version([appliance(duty_cycle_percent=100, days_per_week=7)]) == legacy_version
    assert generate_household_snapshot_version([appliance(duty_cycle_percent=40)]) != legacy_version
    assert generate_household_snapshot_version([appliance(days_per_week=5)]) != legacy_version


def test_dashboard_total_uses_running_share(storage):
    storage.appliances.insert_many([
        appliance().model_dump(),  # 14.4 kWh
        appliance(id="ref", **FRIDGE, duty_cycle_percent=40).model_dump(),  # 43.2 kWh
    ])
    data = client.get("/dashboard/summary").json()
    assert data["total_monthly_kwh"] == pytest.approx(57.6)


def test_admin_report_reads_running_share(storage):
    storage.appliances.insert_one(appliance(id="ref", **FRIDGE, duty_cycle_percent=40).model_dump())
    repo = ReportRepository(storage.users, storage.monthly_energy, storage.appliances,
                            storage.sessions, storage.saving_tips)
    report = ReportService(repo).build("appliances", "2026-01", "2026-10", None)
    assert report.totals["monthly_kwh"] == pytest.approx(43.2)


def test_calculated_tip_savings_use_running_share():
    service = saving_service()
    fans = appliance(duty_cycle_percent=50, days_per_week=7)  # 7.2 kWh a month
    context = HouseholdAnalysisContext("session-a", "home-a", "snapshot", 12.5, [fans])
    prompt = service._build_household_prompt(context)
    assert "Runs at rated watts: 50% of on-time" in prompt
    assert "7.2 kWh/month" in prompt
    evaluation = ApplianceEvaluationItem(
        appliance_id="fan", analysis_status="HAS_RECOMMENDATIONS",
        tips=[AISavingTipItem(title="Reduce usage", description="Use the fan one hour less.",
            tip_type="CALCULATED", effort_level="LOW", recommended_daily_usage_reduction_hours=1)],
    )
    created = asyncio.run(service._process_appliance_evaluation(context, evaluation, {}))[0]
    assert created.appliance_monthly_kwh == pytest.approx(7.2)
    # 60 W x 1 h x 30 days x 50% = 0.9 kWh -> PHP 11.25 at PHP 12.50/kWh (was 22.50 at full power)
    assert created.estimated_monthly_savings == 11.25
