"""Saved tips remain available when generation is not configured."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
import mongomock
import pymongo
import pytest
import app.database.redis

pymongo.MongoClient = MagicMock()
if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1
app.database.redis.redis_client.expire.return_value = True

from fastapi.testclient import TestClient
from app.main import app
import app.dependencies.services as providers
from app.dependencies.auth import get_current_user
from app.dependencies.system import require_ai_enabled
from app.dependencies.repositories import (
    get_saving_tip_session_repository, get_saving_tip_repository, get_appliance_repository,
    get_user_repository, get_bill_repository, get_saving_tip_guard_repository,
)
from app.database.models import ApplianceInDB, SavingTipInDB, SavingTipSessionInDB, UserInDB
from app.repositories.appliance import ApplianceRepository
from app.repositories.bill import BillRepository
from app.repositories.saving_tip import SavingTipRepository
from app.repositories.saving_tip_session import SavingTipSessionRepository
from app.repositories.saving_tip_guard import SavingTipGuardRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.saving_tip import HouseholdEvaluationResult
from app.utils.recommendation_context import build_basis, basis_version


@pytest.fixture
def saved_tips(monkeypatch):
    now = datetime.now(timezone.utc)
    db = mongomock.MongoClient().watttipid_dev_offline_tips
    db.users.insert_one(UserInDB(id="home", email="home@example.com", first_name="Saved", last_name="Tips").model_dump())
    appliances = [ApplianceInDB(id=f"fan-{i}", user_id="home", name=f"Fan {i}", category="Cooling",
        wattage_watts=60, daily_usage_hours=8, created_at=now, updated_at=now) for i in range(5)]
    db.appliances.insert_many([a.model_dump() for a in appliances])
    basis = build_basis(appliances, 12.5, [], now)
    db.sessions.insert_one(SavingTipSessionInDB(id="session", user_id="home", active_appliance_count=5,
        household_snapshot_version=basis_version(basis), status="COMPLETED", basis=basis, completed_at=now).model_dump())
    db.tips.insert_one(SavingTipInDB(id="tip", user_id="home", session_id="session", basis=basis,
        appliance_id="fan-0", appliance_name="Fan 0", appliance_category="Cooling", appliance_wattage_watts=60,
        appliance_daily_usage_hours=8, appliance_monthly_kwh=14.4, title="Turn off the fan in empty rooms",
        description="Synthetic saved tip", priority="LOW", effort_level="LOW", tip_type="CALCULATED",
        recommended_daily_usage_reduction_hours=1, estimated_monthly_savings=22.5).model_dump())
    repos = {
        get_saving_tip_session_repository: SavingTipSessionRepository(db.sessions),
        get_saving_tip_repository: SavingTipRepository(db.tips),
        get_appliance_repository: ApplianceRepository(db.appliances),
        get_user_repository: UserRepository(db.users), get_bill_repository: BillRepository(db.bills),
        get_saving_tip_guard_repository: SavingTipGuardRepository(db.guards),
    }
    previous = dict(app.dependency_overrides)
    def constant(value):
        def provide():
            return value
        return provide
    for dependency, repo in repos.items():
        app.dependency_overrides[dependency] = constant(repo)
    app.dependency_overrides[get_current_user] = lambda: User(id="home", email="home@example.com",
        first_name="Saved", last_name="Tips", barangay_city="Test", is_active=True, created_at=now)
    app.dependency_overrides[require_ai_enabled] = lambda: None
    monkeypatch.setattr(providers, "GEMINI_API_KEY", "")
    monkeypatch.setattr(providers, "GEMINI_MODEL", "")
    constructor = MagicMock(side_effect=AssertionError("Saved-tip reads must not initialize Gemini"))
    monkeypatch.setattr(providers, "ChatGoogleGenerativeAI", constructor)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, db, constructor
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("path", ["/saving-tips", "/saving-tips/summary", "/saving-tips/analysis-status"])
def test_saved_tip_reads_do_not_need_gemini(saved_tips, path):
    client, _, constructor = saved_tips
    response = client.get(path)
    assert response.status_code == 200, response.text
    if path == "/saving-tips":
        assert response.json()[0]["id"] == "tip"
    constructor.assert_not_called()


def test_marking_a_saved_tip_complete_does_not_need_gemini(saved_tips):
    client, _, constructor = saved_tips
    result = client.patch("/saving-tips/tip/status", json={"status": "completed"})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    constructor.assert_not_called()


def test_unconfigured_generation_returns_503_without_claiming_a_session(saved_tips):
    client, db, constructor = saved_tips
    result = client.post("/saving-tips/generate")
    assert result.status_code == 503, result.text
    assert "configured" in result.json()["detail"]
    assert db.sessions.count_documents({}) == 1
    assert db.guards.count_documents({}) == 0
    constructor.assert_not_called()


def test_configured_generation_still_uses_provider_and_completes(saved_tips, monkeypatch):
    client, db, constructor = saved_tips
    monkeypatch.setattr(providers, "GEMINI_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(providers, "GEMINI_MODEL", "synthetic-test-model")
    model = MagicMock()
    structured = AsyncMock()
    structured.ainvoke.return_value = HouseholdEvaluationResult(evaluations=[
        {"appliance_id": f"fan-{i}", "analysis_status": "EFFICIENT", "tips": []} for i in range(5)
    ])
    model.with_structured_output.return_value = structured
    constructor.side_effect = None
    constructor.return_value = model
    response = client.post("/saving-tips/generate")
    assert response.status_code == 202, response.text
    session = db.sessions.find_one({"id": response.json()["session_id"]})
    assert session["status"] == "COMPLETED"
    constructor.assert_called_once_with(model="synthetic-test-model", google_api_key="synthetic-test-key")
    structured.ainvoke.assert_awaited_once()
