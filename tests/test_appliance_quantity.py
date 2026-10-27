"""Quantity contract, real repository persistence, and cross-feature calculations.

MongoDB operations run against disposable in-memory collections, never Atlas.
"""

# pylint: disable=wrong-import-position
import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import mongomock
import pymongo
import pytest
from pydantic import ValidationError

pymongo.MongoClient = MagicMock()
import app.database.redis

if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1
app.database.redis.redis_client.expire.return_value = True

from fastapi.testclient import TestClient
from app.main import app
from app.database.models import ApplianceInDB, SavingTipInDB, UserInDB, UserSettings
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import (
    get_appliance_repository,
    get_monthly_energy_repository,
    get_saving_tip_repository,
    get_user_repository,
)
from app.repositories.appliance import ApplianceRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.report import ReportRepository
from app.repositories.saving_tip import SavingTipRepository
from app.schemas.auth import User
from app.schemas.energy import ApplianceCreate, ApplianceUpdate
from app.schemas.saving_tip import AISavingTipItem, ApplianceEvaluationItem
from app.services.report_service import ReportService
from app.services.saving_tip_service import HouseholdAnalysisContext, SavingTipService
from app.tools.agent_tools import (
    create_add_user_appliance_tool,
    create_update_user_appliance_tool,
)
from app.utils.energy_calc import calculate_appliance_kwh
from app.utils.household_snapshot import generate_household_snapshot_version

NOW = datetime.now(timezone.utc)
BASE = dict(name="Fans", category="Cooling", wattage_watts=60, daily_usage_hours=8)


def appliance(**changes):
    return ApplianceInDB(
        **(dict(id="fan", user_id="home-a", created_at=NOW, updated_at=NOW, **BASE) | changes)
    )


def tip(**changes):
    return SavingTipInDB(**(dict(
        id="tip-a", user_id="home-a", appliance_id="fan", appliance_name="Fans",
        appliance_category="Cooling", appliance_wattage_watts=60,
        appliance_daily_usage_hours=8, appliance_monthly_kwh=14.4,
        title="Reduce usage", description="Reduce each fan by one hour daily.",
        priority="LOW", effort_level="LOW", tip_type="CALCULATED", status="active",
    ) | changes))


@pytest.fixture
def storage():
    db = mongomock.MongoClient().quantity_tests
    db.users.insert_one(UserInDB(
        id="home-a", email="quantity@example.com", first_name="Quantity", last_name="Test",
        settings=UserSettings(electricity_rate_php_kwh=12.5),
    ).model_dump())
    repos = {
        get_appliance_repository: ApplianceRepository(db.appliances),
        get_monthly_energy_repository: MonthlyEnergyRepository(db.monthly_energy),
        get_saving_tip_repository: SavingTipRepository(db.saving_tips),
    }
    user_repo = MagicMock()
    user_repo.get_by_id.return_value = UserInDB(**db.users.find_one({"id": "home-a"}))
    repos[get_user_repository] = user_repo
    previous = dict(app.dependency_overrides)
    def provide(repository):
        def dependency_override():
            return repository
        return dependency_override

    for dependency, repo in repos.items():
        app.dependency_overrides[dependency] = provide(repo)
    app.dependency_overrides[get_current_user] = lambda: User(
        id="home-a", email="quantity@example.com", first_name="Quantity", last_name="Test",
        is_active=True, barangay_city="Test City", created_at=NOW,
    )
    yield db
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


client = TestClient(app)


@pytest.mark.parametrize("value", [0, -1, 1.5, 1.0, True, False, "2", None])
@pytest.mark.parametrize("method,path", [
    ("POST", "/energy/appliances"), ("PUT", "/energy/appliances/fan"),
])
def test_quantity_rejects_non_positive_or_non_integer_json(storage, value, method, path):
    storage.appliances.insert_one(appliance().model_dump())
    payload = (BASE if method == "POST" else {}) | {"quantity": value}
    response = client.request(method, path, json=payload)
    assert response.status_code == 422
    assert any(e["loc"][-1] == "quantity" for e in response.json()["detail"])
    assert storage.appliances.count_documents({}) == 1
    assert storage.appliances.find_one({"id": "fan"})["quantity"] == 1


def test_create_persists_quantity_and_returns_group_consumption(storage):
    response = client.post("/energy/appliances", json=BASE | {"quantity": 3})
    assert response.status_code == 201
    data = response.json()
    assert data["quantity"] == 3
    assert data["monthly_kwh"] == pytest.approx(43.2)
    assert storage.appliances.find_one({"id": data["id"]})["quantity"] == 3
    listed = client.get("/energy/appliances").json()[0]
    assert listed["quantity"] == 3
    assert listed["monthly_kwh"] == pytest.approx(43.2)


def test_old_clients_and_legacy_documents_default_to_one_without_rewriting(storage):
    doc = appliance().model_dump()
    doc.pop("quantity")
    storage.appliances.insert_one(doc)
    data = client.get("/energy/appliances").json()[0]
    assert data["quantity"] == 1
    assert data["monthly_kwh"] == 14.4
    assert "quantity" not in storage.appliances.find_one({"id": "fan"})
    created = client.post("/energy/appliances", json=BASE)
    assert created.status_code == 201
    assert created.json()["quantity"] == 1


def test_update_quantity_invalidates_tips_but_unrelated_edit_preserves_it(storage):
    storage.appliances.insert_one(appliance(
        analysis_status="HAS_RECOMMENDATIONS", analysis_session_id="old-session",
    ).model_dump())
    storage.saving_tips.insert_one(tip().model_dump())
    updated = client.put("/energy/appliances/fan", json={"quantity": 3})
    assert updated.status_code == 200
    assert updated.json()["monthly_kwh"] == pytest.approx(43.2)
    assert updated.json()["analysis_status"] == "NOT_ANALYZED"
    assert updated.json()["analysis_session_id"] is None
    assert storage.saving_tips.find_one({"id": "tip-a"})["status"] == "outdated"
    unchanged = client.put("/energy/appliances/fan", json={"icon": "wind"})
    assert unchanged.status_code == 200
    assert unchanged.json()["quantity"] == 3
    assert storage.appliances.find_one({"id": "fan"})["quantity"] == 3
    reset = client.put("/energy/appliances/fan", json={"quantity": 1})
    assert reset.json()["monthly_kwh"] == 14.4


def test_same_quantity_does_not_invalidate_current_analysis(storage):
    storage.appliances.insert_one(appliance(
        quantity=3, analysis_status="HAS_RECOMMENDATIONS", analysis_session_id="session-a",
    ).model_dump())
    storage.saving_tips.insert_one(tip(appliance_quantity=3).model_dump())
    response = client.put("/energy/appliances/fan", json={"quantity": 3})
    assert response.status_code == 200
    assert response.json()["analysis_session_id"] == "session-a"
    assert storage.saving_tips.find_one({"id": "tip-a"})["status"] == "active"


def test_foreign_quantity_cannot_be_read_or_updated(storage):
    storage.appliances.insert_one(appliance(user_id="home-b", quantity=4).model_dump())
    assert client.get("/energy/appliances").json() == []
    assert client.put("/energy/appliances/fan", json={"quantity": 2}).status_code == 404
    assert storage.appliances.find_one({"id": "fan"})["quantity"] == 4


def test_dashboard_categories_cost_and_projection_use_units(storage):
    storage.appliances.insert_many([
        appliance(quantity=3).model_dump(),
        appliance(id="lamp", name="Lights", category="Lighting", wattage_watts=20,
                  daily_usage_hours=5, quantity=2).model_dump(),
        appliance(id="off", quantity=9, is_active=False).model_dump(),
        appliance(id="foreign", quantity=9, user_id="home-b").model_dump(),
    ])
    data = client.get("/dashboard/summary").json()
    assert data["total_monthly_kwh"] == 49.2
    assert data["estimated_monthly_cost"] == 615
    assert data["appliance_count"] == 2
    assert data["appliance_unit_count"] == 5
    assert data["estimation_days"] == 30
    shares = {s["category"]: s for s in data["category_shares"]}
    assert shares["Cooling"]["kwh"] == 43.2
    assert shares["Cooling"]["percentage"] == 87.8
    assert shares["Lighting"]["kwh"] == 6
    assert data["monthly_trend"][-1]["kwh"] == 49.2
    assert data["monthly_trend"][-1]["cost"] == 615


def test_projection_does_not_rewrite_saved_bill_history(storage):
    storage.appliances.insert_one(appliance(quantity=3).model_dump())
    month = NOW.strftime("%Y-%m")
    storage.monthly_energy.insert_one(dict(user_id="home-a", month=month, kwh=10, cost_php=150))
    data = client.get("/dashboard/summary").json()
    assert data["total_monthly_kwh"] == 43.2
    assert data["monthly_trend"] == [dict(month=month, kwh=10, cost=150, source_bill_id=None, is_bill_linked=False)]
    assert storage.monthly_energy.find_one({"user_id": "home-a"})["kwh"] == 10


def test_admin_report_reads_quantities_with_legacy_fallback(storage):
    legacy = appliance(id="lamp", category="Lighting", wattage_watts=20, daily_usage_hours=5).model_dump()
    legacy.pop("quantity")
    storage.appliances.insert_many([appliance(quantity=3).model_dump(), legacy])
    repo = ReportRepository(storage.users, storage.monthly_energy, storage.appliances,
                            storage.sessions, storage.saving_tips)
    report = ReportService(repo).build("appliances", "2026-01", "2026-10", None)
    assert report.totals["monthly_kwh"] == 46.2
    assert report.totals["appliances"] == 2  # record-count contract is unchanged
    assert sum(r["monthly_kwh"] for r in report.rows) == pytest.approx(46.2)


def test_legacy_snapshot_stays_valid_and_quantity_changes_snapshot():
    one = appliance()
    legacy_version = "fan:Fans:Cooling:60.0:8.0:True"
    assert generate_household_snapshot_version([one]) == legacy_version
    assert generate_household_snapshot_version([appliance(quantity=2)]) != legacy_version
    assert generate_household_snapshot_version([appliance(quantity=3)]) != generate_household_snapshot_version([appliance(quantity=2)])


@pytest.mark.parametrize("quantity,days,expected", [(1,30,14.4),(3,30,43.2),(2,28,26.88),(4,31,59.52)])
def test_calculation_uses_units_and_requested_period(quantity, days, expected):
    assert calculate_appliance_kwh(60, 8, quantity, days) == pytest.approx(expected)


def saving_service():
    session_repo = MagicMock()
    session_repo.get_latest_completed_session.return_value = None
    return SavingTipService(session_repo, MagicMock(), MagicMock(), MagicMock(), AsyncMock(), MagicMock())


def test_savings_context_and_generated_snapshots_use_same_quantity():
    service = saving_service()
    fans = appliance(quantity=3)
    context = HouseholdAnalysisContext("session-a", "home-a", "snapshot", 12.5, [fans])
    prompt = service._build_household_prompt(context)
    assert "Quantity: 3" in prompt
    assert "43.2 kWh/month" in prompt
    evaluation = ApplianceEvaluationItem(
        appliance_id="fan", analysis_status="HAS_RECOMMENDATIONS",
        tips=[AISavingTipItem(title="Reduce usage", description="Use each fan less.",
            tip_type="CALCULATED", effort_level="LOW", recommended_daily_usage_reduction_hours=1)],
    )
    created = asyncio.run(service._process_appliance_evaluation(context, evaluation, {}))[0]
    assert created.appliance_quantity == 3
    assert created.appliance_monthly_kwh == pytest.approx(43.2)
    assert created.estimated_monthly_savings == 67.5
    assert service._to_response(created).appliance_quantity == 3
    service.appliance_repo.get_active_user_appliances.return_value = [fans]
    service.user_repo.get_by_id.return_value = UserInDB(
        id="home-a", email="quantity@example.com", first_name="A", last_name="B",
        settings=UserSettings(electricity_rate_php_kwh=12.5),
    )
    service.get_user_tips = lambda _user_id: [service._to_response(created)]
    summary = service.get_user_tips_summary("home-a")
    assert summary.percentage_bill_reduction == 12.5


def test_ai_tools_forward_quantity_and_preserve_it_when_omitted():
    service = MagicMock()
    response = appliance(quantity=3).model_dump() | {"monthly_kwh": 43.2}
    from app.schemas.energy import ApplianceResponse
    service.create_appliance.return_value = ApplianceResponse(**response)
    service.update_appliance.return_value = ApplianceResponse(**response)
    add = create_add_user_appliance_tool("home-a", service)
    result = add.invoke(BASE | {"quantity": 3})
    assert result.success
    assert service.create_appliance.call_args.args[1].quantity == 3
    update = create_update_user_appliance_tool("home-a", service)
    assert update.invoke({"appliance_id": "fan", "quantity": 4}).success
    assert service.update_appliance.call_args.args[2].quantity == 4
    assert update.invoke({"appliance_id": "fan", "name": "Fans renamed"}).success
    assert "quantity" not in service.update_appliance.call_args.args[2].model_dump(exclude_unset=True)


def test_schema_defaults_and_legacy_tip_snapshot():
    assert ApplianceCreate(**BASE).quantity == 1
    assert "quantity" not in ApplianceUpdate().model_dump(exclude_unset=True)
    legacy = tip().model_dump()
    legacy.pop("appliance_quantity")
    assert SavingTipInDB(**legacy).appliance_quantity == 1
    with pytest.raises(ValidationError):
        ApplianceInDB(**(appliance().model_dump() | {"quantity": False}))
