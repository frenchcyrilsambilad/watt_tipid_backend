"""Focused recommendation API/storage checks; no live database, AI or web calls."""

# pylint: disable=wrong-import-position
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import mongomock
import pymongo
import pytest
from pydantic import ValidationError

pymongo.MongoClient = MagicMock()
import app.database.redis
if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1

from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from app.main import app
from app.database.models import (
    ApplianceInDB, BillInDB, SavingTipInDB, SavingTipSessionInDB, UserInDB, UserSettings,
)
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_saving_tip_service, get_saving_tip_generation_service
from app.dependencies.system import require_ai_enabled
from app.repositories.appliance import ApplianceRepository
from app.repositories.bill import BillRepository
from app.repositories.saving_tip import SavingTipRepository
from app.repositories.saving_tip_session import SavingTipSessionRepository
from app.repositories.saving_tip_guard import SavingTipGuardRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.saving_tip import AISavingTipItem, ApplianceEvaluationItem, HouseholdEvaluationResult
from app.services.saving_tip_service import SavingTipService
from app.utils.recommendation_context import basis_version

NOW = datetime(2026, 10, 26, 4, tzinfo=timezone.utc)


def candidate(**changes):
    return AISavingTipItem(**(dict(title="Reduce fan use", description="Use each fan one hour less each day.",
                                  tip_type="CALCULATED", effort_level="LOW",
                                  recommended_daily_usage_reduction_hours=1) | changes))


def bill(ident="latest", owner="home-a", **changes):
    return BillInDB(**(dict(id=ident, user_id=owner, provider="VECO",
        billing_period_start="2026-09-25", billing_period_end="2026-10-25", billing_month="2026-10",
        kwh=310, amount_due_php=4030, due_date="2026-11-05", source="manual") | changes))


@pytest.fixture
def system():
    db = mongomock.MongoClient().bill_aware_tips
    db.tips.create_index("dedup_key", unique=True, partialFilterExpression={"dedup_key": {"$type": "string"}})
    for ident in ("home-a", "home-b"):
        db.users.insert_one(UserInDB(id=ident, email=ident + "@example.com", first_name="Private", last_name="User",
                                    settings=UserSettings(electricity_rate_php_kwh=12.5)).model_dump())
    for i in range(5):
        db.appliances.insert_one(ApplianceInDB(id=f"fan-{i}", user_id="home-a", name=f"Fan {i}",
            category="Cooling", wattage_watts=60, quantity=3, daily_usage_hours=8,
            created_at=NOW, updated_at=NOW).model_dump())
    db.bills.insert_one(bill().model_dump())
    model = MagicMock()
    structured = AsyncMock()
    structured.ainvoke.return_value = HouseholdEvaluationResult(evaluations=[ApplianceEvaluationItem(
        appliance_id=f"fan-{i}", analysis_status="HAS_RECOMMENDATIONS", tips=[candidate()],
    ) for i in range(5)])
    model.with_structured_output.return_value = structured
    now = [NOW]
    service = SavingTipService(SavingTipSessionRepository(db.sessions), SavingTipRepository(db.tips),
        ApplianceRepository(db.appliances), UserRepository(db.users), AsyncMock(), model,
        BillRepository(db.bills), SavingTipGuardRepository(db.guards), lambda: now[0])
    who = ["home-a"]
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_current_user] = lambda: User(id=who[0], email=who[0]+"@example.com",
        first_name="Private", last_name="User", is_active=True, barangay_city="Cebu", created_at=NOW)
    app.dependency_overrides[require_ai_enabled] = lambda: None
    app.dependency_overrides[get_saving_tip_service] = lambda: service
    app.dependency_overrides[get_saving_tip_generation_service] = lambda: service
    with TestClient(app) as client:
        yield SimpleNamespace(db=db, service=service, client=client, now=now, who=who, model=structured)
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


def generate(s):
    response = s.client.post("/saving-tips/generate")
    assert response.status_code == 202, response.text
    return response.json()


def queued(s):
    result = s.service.start_household_analysis("home-a", BackgroundTasks())
    return result.session_id, s.db.sessions.find_one({"id": result.session_id})["household_snapshot_version"]


def test_bill_context_is_frozen_private_and_uses_configured_rate(system):
    s = system
    accepted = generate(s)
    basis = accepted["basis"]
    assert basis["electricity_rate_php_kwh"] == 12.5
    assert basis["bill"]["id"] == "latest"
    assert basis["bill"]["period_days"] == 31
    assert basis["bill"]["effective_total_price_php_kwh"] == 13
    assert basis["bill"]["normalized_30_day_kwh"] == 300
    assert basis["bill"]["normalized_30_day_amount_php"] == 3900
    tips = s.client.get("/saving-tips").json()
    assert len(tips) == 5
    assert all(t["basis"] == basis for t in tips)
    assert all(t["estimated_monthly_savings"] == 67.5 for t in tips)
    assert all(t["appliance_quantity"] == 3 for t in tips)
    assert "Private" not in str(basis) and "example.com" not in str(basis)
    prompt = s.model.ainvoke.call_args.args[0][1].content
    assert "31 billing days" in prompt and "4030" in prompt and "PHP 12.5/kWh" in prompt
    assert "not the calculation tariff" in prompt
    assert s.db.guards.find_one({"_id": "home-a"})["published_session_id"] == accepted["session_id"]


def test_bill_selection_ignores_future_foreign_and_older_bills(system):
    s = system
    s.db.bills.insert_many([
        bill("foreign", owner="home-b", amount_due_php=99999).model_dump(),
        bill("future", billing_period_end="2026-11-25", billing_month="2026-11").model_dump(),
        bill("older", billing_period_start="2026-08-01", billing_period_end="2026-08-31", billing_month="2026-08").model_dump(),
    ])
    generate(s)
    prompt = s.model.ainvoke.call_args.args[0][1].content
    assert "99999" not in prompt and "2026-11-25" not in prompt
    assert s.client.get("/saving-tips/analysis-status").json()["analyzed_basis"]["bill"]["id"] == "latest"


def test_no_saved_bill_keeps_appliance_estimates_and_explains_fallback(system):
    s = system
    s.db.bills.delete_many({})
    assert generate(s)["basis"]["bill"] is None
    assert "No eligible ended saved bill" in s.model.ainvoke.call_args.args[0][1].content
    assert s.client.get("/saving-tips/summary").json()["total_potential_monthly_savings"] == 337.5


@pytest.mark.parametrize("change,reason", [
    ("rate", "rate_changed"), ("bill_amount", "bill_changed"), ("bill_kwh", "bill_changed"),
    ("bill_period", "bill_changed"), ("bill_delete", "bill_changed"), ("bill_new", "bill_changed"),
    ("appliance_hours", "appliances_changed"), ("appliance_quantity", "appliances_changed"),
    ("appliance_delete", "appliances_changed"),
])
def test_input_changes_withdraw_estimates_without_rewriting_original_basis(system, change, reason):
    s = system
    generate(s)
    original = s.client.get("/saving-tips").json()[0]
    assert s.client.patch(f"/saving-tips/{original['id']}/status", json={"status": "completed"}).status_code == 200
    if change == "rate":
        s.db.users.update_one({"id": "home-a"}, {"$set": {"settings.electricity_rate_php_kwh": 15}})
    elif change == "bill_delete":
        s.db.bills.delete_many({})
    elif change == "bill_new":
        s.db.bills.insert_one(bill("new", billing_period_end="2026-10-26").model_dump())
    elif change.startswith("bill_"):
        fields = {"bill_amount": {"amount_due_php": 4200}, "bill_kwh": {"kwh": 320},
                  "bill_period": {"billing_period_start": "2026-09-26"}}[change]
        s.db.bills.update_one({"id": "latest"}, {"$set": fields})
    else:
        field, value = {"appliance_hours": ("daily_usage_hours", 7),
                        "appliance_quantity": ("quantity", 2), "appliance_delete": ("is_active", False)}[change]
        s.db.appliances.update_one({"id": "fan-0"}, {"$set": {field: value}})
    status = s.client.get("/saving-tips/analysis-status").json()
    assert status["is_household_outdated"] and reason in status["outdated_reasons"]
    summary = s.client.get("/saving-tips/summary").json()
    assert summary["total_potential_monthly_savings"] == 0
    assert summary["completed_estimated_monthly_savings"] == 0
    tips = s.client.get("/saving-tips").json()
    assert all(t["status"] == "outdated" and reason in t["review_reasons"] for t in tips)
    preserved = next(t for t in tips if t["id"] == original["id"])
    assert preserved["basis"] == original["basis"]
    assert preserved["estimated_monthly_savings"] == original["estimated_monthly_savings"]
    assert s.client.patch(f"/saving-tips/{original['id']}/status", json={"status": "completed"}).status_code == 400
    # Deletion also leaves fewer than the minimum five active appliances.
    assert s.client.post("/saving-tips/generate").status_code == (400 if change == "appliance_delete" else 429)


def test_irrelevant_or_foreign_changes_do_not_invalidate_analysis(system):
    s = system
    generate(s)
    s.db.bills.update_one({"id": "latest"}, {"$set": {"due_date": "2026-11-10"}})
    s.db.bills.insert_one(bill("other", owner="home-b", amount_due_php=99999).model_dump())
    s.db.bills.insert_one(bill("future", billing_period_end="2026-11-25").model_dump())
    s.db.appliances.update_one({"id": "fan-0"}, {"$set": {"icon": "wind", "updated_at": NOW + timedelta(seconds=5)}})
    assert not s.client.get("/saving-tips/analysis-status").json()["is_household_outdated"]
    assert all(t["status"] == "active" for t in s.client.get("/saving-tips").json())


def test_enforces_one_calculated_action_across_repeated_model_evaluations(system):
    s = system
    repeated = ApplianceEvaluationItem(appliance_id="fan-0", analysis_status="HAS_RECOMMENDATIONS",
        tips=[candidate(), candidate(title="Another hour reduction", recommended_daily_usage_reduction_hours=2),
              candidate(title="Clean your fan", tip_type="REFERENCE"),
              candidate(title="Clean it again", tip_type="REFERENCE")])
    s.model.ainvoke.return_value = HouseholdEvaluationResult(evaluations=[repeated, repeated,
        ApplianceEvaluationItem(appliance_id="foreign-appliance", analysis_status="HAS_RECOMMENDATIONS", tips=[candidate()])])
    generate(s)
    tips = s.client.get("/saving-tips").json()
    assert len(tips) == 2
    assert {t["tip_type"] for t in tips} == {"CALCULATED", "REFERENCE"}
    assert s.client.get("/saving-tips/summary").json()["combined_estimated_monthly_savings"] == 67.5
    calculated = next(t for t in tips if t["tip_type"] == "CALCULATED")
    s.client.patch(f"/saving-tips/{calculated['id']}/status", json={"status": "completed"})
    summary = s.client.get("/saving-tips/summary").json()
    assert summary["total_potential_monthly_savings"] == 0
    assert summary["completed_estimated_monthly_savings"] == 67.5
    assert summary["combined_estimated_monthly_savings"] == 67.5
    assert next(t for t in tips if t["tip_type"] == "REFERENCE")["estimated_monthly_savings"] is None


@pytest.mark.parametrize("hours", [0, None, 0.01, 24])
def test_reduction_is_not_invented_and_is_bounded_by_actual_usage(system, hours):
    s = system
    s.model.ainvoke.return_value = HouseholdEvaluationResult(evaluations=[ApplianceEvaluationItem(
        appliance_id="fan-0", analysis_status="HAS_RECOMMENDATIONS", tips=[candidate(recommended_daily_usage_reduction_hours=hours)])])
    generate(s)
    tips = s.client.get("/saving-tips").json()
    if not hours:
        assert tips == []
    else:
        assert tips[0]["recommended_daily_usage_reduction_hours"] == min(hours, 8)
        assert tips[0]["estimated_monthly_savings"] == round(0.06 * 3 * min(hours, 8) * 30 * 12.5, 2)


@pytest.mark.parametrize("hours", [-1, float("nan"), float("inf"), 25])
def test_model_rejects_invalid_numeric_reductions(hours):
    with pytest.raises(ValidationError):
        candidate(recommended_daily_usage_reduction_hours=hours)


def test_exact_duplicate_action_is_not_repeated_as_a_reference(system):
    s = system
    s.model.ainvoke.return_value = HouseholdEvaluationResult(evaluations=[ApplianceEvaluationItem(
        appliance_id="fan-0", analysis_status="HAS_RECOMMENDATIONS",
        tips=[candidate(tip_type="REFERENCE"), candidate()])])
    generate(s)
    assert [t["tip_type"] for t in s.client.get("/saving-tips").json()] == ["CALCULATED"]


def test_legacy_duplicates_cannot_inflate_active_or_completed_totals(system):
    s = system
    generate(s)
    tip = s.db.tips.find_one({"appliance_id": "fan-0"})
    tip.pop("_id")
    tip.pop("dedup_key")
    tip.update(id="old-duplicate", status="completed")
    s.db.tips.insert_one(tip)
    tips = s.client.get("/saving-tips").json()
    original = next(t for t in tips if t["appliance_id"] == "fan-0" and t["id"] != "old-duplicate")
    assert original["status"] == "outdated"
    assert "overlapping_recommendation" in original["review_reasons"]
    summary = s.client.get("/saving-tips/summary").json()
    assert summary["completed_estimated_monthly_savings"] == 67.5
    assert summary["total_potential_monthly_savings"] == 270
    assert summary["combined_estimated_monthly_savings"] == 337.5


def test_legacy_unknown_basis_is_marked_for_review_instead_of_repriced(system):
    s = system
    generate(s)
    s.db.guards.delete_many({})
    s.db.sessions.update_many({}, {"$unset": {"basis": ""}})
    s.db.tips.update_many({}, {"$unset": {"basis": "", "dedup_key": ""}})
    tips = s.client.get("/saving-tips").json()
    assert all(t["status"] == "outdated" and "legacy_context_unknown" in t["review_reasons"] for t in tips)
    assert all(t["estimated_monthly_savings"] == 67.5 for t in tips)
    assert s.client.get("/saving-tips/summary").json()["total_potential_monthly_savings"] == 0


def test_concurrent_starts_share_one_slot_even_with_racing_session_reads(system):
    s = system
    # Deliberately simulate all callers reading 'no running session' at once.
    s.service._expire_in_progress = lambda _user: None
    def attempt(_):
        try:
            return s.service.start_household_analysis("home-a", BackgroundTasks()).session_id
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(12)))
    assert sum(isinstance(r, str) for r in results) == 1
    assert results.count(409) == 11
    assert s.db.sessions.count_documents({}) == 1


def test_duplicate_background_delivery_and_repeated_persistence_are_harmless(system):
    s = system
    session_id, version = queued(s)
    asyncio.run(s.service.run_household_analysis_async(session_id, "home-a", version))
    asyncio.run(s.service.run_household_analysis_async(session_id, "home-a", version))
    assert s.model.ainvoke.await_count == 1
    tips = s.service.saving_tip_repo.get_tips_by_session(session_id, "home-a")
    s.service.saving_tip_repo.create_tips(tips)
    assert s.db.tips.count_documents({}) == 5


def test_stale_cooldown_read_cannot_start_another_successful_analysis(system):
    s = system
    generate(s)
    s.service._published_session = lambda _: None
    with pytest.raises(HTTPException) as error:
        s.service.start_household_analysis("home-a", BackgroundTasks())
    assert error.value.status_code == 429
    assert s.db.sessions.count_documents({}) == 1


@pytest.mark.parametrize("when", ["queued", "model", "source"])
def test_mid_analysis_context_change_never_publishes_new_tips(system, when):
    s = system
    session_id, version = queued(s)
    result = s.model.ainvoke.return_value
    if when == "queued":
        s.db.bills.update_one({"id": "latest"}, {"$set": {"kwh": 400}})
    elif when == "model":
        async def changed_model(_messages):
            s.db.users.update_one({"id": "home-a"}, {"$set": {"settings.electricity_rate_php_kwh": 18}})
            return result
        s.model.ainvoke.side_effect = changed_model
    else:
        for evaluation in result.evaluations:
            evaluation.tips[0].requires_source = True
        async def changed_source(**kwargs):
            s.db.bills.delete_many({})
            return SimpleNamespace(success=False)
        s.service.web_search_service.search.side_effect = changed_source
    asyncio.run(s.service.run_household_analysis_async(session_id, "home-a", version))
    assert s.db.sessions.find_one({"id": session_id})["status"] == "OUTDATED"
    assert s.db.tips.count_documents({}) == 0
    assert s.db.guards.find_one({"_id": "home-a"})["published_session_id"] is None
    assert s.client.get("/saving-tips").json() == []


def test_failed_refresh_retains_previous_published_batch_and_consumes_no_new_quota(system):
    s = system
    first = generate(s)
    s.now[0] += timedelta(days=1, seconds=1)
    s.model.ainvoke.side_effect = RuntimeError("Synthetic provider outage")
    second = generate(s)
    assert s.db.sessions.find_one({"id": second["session_id"]})["status"] == "FAILED"
    assert s.db.guards.find_one({"_id": "home-a"})["published_session_id"] == first["session_id"]
    assert len(s.client.get("/saving-tips").json()) == 5
    s.model.ainvoke.side_effect = None
    assert s.client.post("/saving-tips/generate").status_code == 202


def test_expired_worker_cannot_overwrite_new_generation(system):
    s = system
    old_id, old_version = queued(s)
    assert s.service.guard_repo.begin("home-a", old_id, s.now[0])
    s.now[0] += timedelta(seconds=181)
    new = generate(s)
    old_context = s.service._load_analysis_context(old_id, "home-a", old_version)
    s.service.saving_tip_session_repo.collection.update_one({"id": old_id}, {"$set": {"status": "IN_PROGRESS"}})
    with pytest.raises(RuntimeError):
        s.service._complete_session(old_context, 0)
    assert s.db.guards.find_one({"_id": "home-a"})["published_session_id"] == new["session_id"]
    assert len(s.client.get("/saving-tips").json()) == 5


def test_private_history_status_and_updates_are_household_scoped(system):
    s = system
    generate(s)
    tip_id = s.client.get("/saving-tips").json()[0]["id"]
    s.who[0] = "home-b"
    assert s.client.get("/saving-tips").json() == []
    assert s.client.get("/saving-tips/summary").json()["total_potential_monthly_savings"] == 0
    assert s.client.get("/saving-tips/analysis-status").json()["current_basis"]["bill"] is None
    assert s.client.patch(f"/saving-tips/{tip_id}/status", json={"status": "completed"}).status_code == 404


def test_old_or_deleted_tips_cannot_be_reactivated(system):
    s = system
    first = generate(s)
    old_tip = s.client.get("/saving-tips").json()[0]
    assert s.client.patch(f"/saving-tips/{old_tip['id']}/status", json={"status": "deleted"}).status_code == 200
    assert s.client.patch(f"/saving-tips/{old_tip['id']}/status", json={"status": "active"}).status_code == 400
    s.now[0] += timedelta(days=1, seconds=1)
    generate(s)
    hidden = s.db.tips.find_one({"session_id": first["session_id"], "status": "active"})
    assert s.client.patch(f"/saving-tips/{hidden['id']}/status", json={"status": "completed"}).status_code == 409


def test_session_is_not_visible_before_atomic_publication(system):
    s = system
    session_id, _version = queued(s)
    s.db.sessions.update_one({"id": session_id}, {"$set": {"status": "COMPLETED"}})
    # Even a partially completed DB write cannot expose an unpublished batch.
    assert s.client.get("/saving-tips").json() == []
    assert s.client.get("/saving-tips/analysis-status").json()["analyzed_basis"] is None


def test_generation_context_fingerprint_is_stable_under_appliance_order(system):
    s = system
    appliances = s.service.appliance_repo.get_active_user_appliances("home-a")
    assert basis_version(s.service._current_basis("home-a", appliances)) == basis_version(s.service._current_basis("home-a", list(reversed(appliances))))


def test_combined_completed_and_active_savings_never_exceed_appliance_budget(system):
    s = system
    for evaluation in s.model.ainvoke.return_value.evaluations:
        evaluation.tips = [candidate(recommended_daily_usage_reduction_hours=24)] * 4
    generate(s)
    tips = s.client.get("/saving-tips").json()
    s.client.patch(f"/saving-tips/{tips[0]['id']}/status", json={"status": "completed"})
    summary = s.client.get("/saving-tips/summary").json()
    assert len(tips) == 5
    assert summary["combined_estimated_monthly_savings"] == 2700
    assert summary["combined_estimated_monthly_savings"] == summary["basis"]["projected_monthly_cost_php"]
    assert summary["total_potential_monthly_savings"] == 2160
    assert summary["completed_estimated_monthly_savings"] == 540


def test_reverting_an_edited_input_does_not_hide_the_need_for_review(system):
    s = system
    generate(s)
    s.db.users.update_one({"id": "home-a"}, {"$set": {"settings.electricity_rate_php_kwh": 15}})
    assert s.client.get("/saving-tips/analysis-status").json()["is_household_outdated"]
    s.db.users.update_one({"id": "home-a"}, {"$set": {"settings.electricity_rate_php_kwh": 12.5}})
    status = s.client.get("/saving-tips/analysis-status").json()
    assert status["is_household_outdated"] and "rate_changed" in status["outdated_reasons"]
    assert all(t["status"] == "outdated" for t in s.client.get("/saving-tips").json())
    s.now[0] += timedelta(days=1, seconds=1)
    generate(s)
    assert not s.client.get("/saving-tips/analysis-status").json()["is_household_outdated"]
    assert all(t["status"] == "active" for t in s.client.get("/saving-tips").json())


def test_empty_or_foreign_model_evaluations_fail_without_consuming_cooldown(system):
    s = system
    for evaluations in ([], [ApplianceEvaluationItem(appliance_id="foreign", analysis_status="EFFICIENT")]):
        s.model.ainvoke.return_value = HouseholdEvaluationResult(evaluations=evaluations)
        result = generate(s)
        assert s.db.sessions.find_one({"id": result["session_id"]})["status"] == "FAILED"
        assert s.db.guards.find_one({"_id": "home-a"})["next_allowed_at"] is None
        assert s.db.tips.count_documents({}) == 0


def test_timeout_leaves_no_published_partial_batch_or_new_cooldown(system, monkeypatch):
    import app.services.saving_tip_service as module
    monkeypatch.setattr(module, "ANALYSIS_TIMEOUT_SECONDS", 0.01)
    s = system
    async def slow(_messages):
        await asyncio.sleep(1)
    s.model.ainvoke.side_effect = slow
    result = generate(s)
    assert s.db.sessions.find_one({"id": result["session_id"]})["status"] == "FAILED"
    guard = s.db.guards.find_one({"_id": "home-a"})
    assert "session_id" not in guard
    assert guard["next_allowed_at"] is None and guard["published_session_id"] is None
    assert s.client.get("/saving-tips").json() == []


def test_worker_cancellation_releases_slot_and_marks_session_failed(system):
    s = system
    session_id, version = queued(s)
    async def run():
        entered = asyncio.Event()
        async def cancelled(_messages):
            entered.set()
            await asyncio.sleep(10)
        s.model.ainvoke.side_effect = cancelled
        worker = asyncio.create_task(s.service.run_household_analysis_async(session_id, "home-a", version))
        await entered.wait()
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
    asyncio.run(run())
    assert s.db.sessions.find_one({"id": session_id})["status"] == "FAILED"
    assert "session_id" not in s.db.guards.find_one({"_id": "home-a"})


def test_partial_persistence_failure_cannot_replace_the_previous_visible_batch(system, monkeypatch):
    s = system
    first = generate(s)
    s.now[0] += timedelta(days=1, seconds=1)
    original = s.service._persist_analysis_results
    def partial(context, tips, statuses):
        original(context, tips, statuses)
        raise RuntimeError("Synthetic failure after writes, before publication")
    monkeypatch.setattr(s.service, "_persist_analysis_results", partial)
    failed = generate(s)
    assert s.db.sessions.find_one({"id": failed["session_id"]})["status"] == "FAILED"
    assert s.db.guards.find_one({"_id": "home-a"})["published_session_id"] == first["session_id"]
    assert {t["session_id"] for t in s.client.get("/saving-tips").json()} == {first["session_id"]}
    assert s.db.appliances.count_documents({"analysis_session_id": failed["session_id"]}) == 0


def test_account_deletion_removes_only_its_generation_guard(system):
    from app.services.admin_user_service import AdminUserService
    s = system
    generate(s)
    s.service.guard_repo.initialize("home-b", None, None)
    repos = [MagicMock() for _ in range(9)]
    repos[0].get_by_id.return_value = UserInDB(id="home-a", email="home-a@example.com", first_name="Private", last_name="User")
    admin = User(id="admin", email="admin@example.com", first_name="Admin", last_name="User",
                 is_active=True, barangay_city="Cebu", created_at=NOW, role="admin")
    service = AdminUserService(*repos, tip_guard_repo=s.service.guard_repo)
    asyncio.run(service.delete_user(admin, "home-a"))
    assert s.db.guards.find_one({"_id": "home-a"}) is None
    assert s.db.guards.find_one({"_id": "home-b"}) is not None


def test_source_search_never_receives_private_bill_or_household_query_text(system):
    s = system
    for evaluation in s.model.ainvoke.return_value.evaluations:
        evaluation.tips[0].requires_source = True
        evaluation.tips[0].source_query = "Private household name bill 4030 personal@example.com"
    s.service.web_search_service.search.return_value = SimpleNamespace(success=True, data=SimpleNamespace(results=[
        SimpleNamespace(title="Unverified", url="https://unverified.example/guide"),
        SimpleNamespace(title="DOE guide", url="https://doe.gov.ph/efficiency"),
    ]))
    generate(s)
    for call in s.service.web_search_service.search.call_args_list:
        query = call.kwargs["query"]
        assert "4030" not in query and "example.com" not in query and "Private" not in query
        assert query.startswith("site:doe.gov.ph")
    assert all(t["source_url"] == "https://doe.gov.ph/efficiency" for t in s.client.get("/saving-tips").json())


@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://doe.gov.ph/guide", "https://doe.gov.ph.evil.example", "https://user@doe.gov.ph/guide"])
def test_unsafe_or_unofficial_source_links_are_not_published(url):
    assert not SavingTipService._official_source_url(url)
