"""Demo subscription state/receipt atomicity, ownership and report reconciliation."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4
import asyncio
import csv
import io
import mongomock
import pytest
import pymongo
import app.database.redis
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

_original_mongo = pymongo.MongoClient
pymongo.MongoClient = MagicMock()
if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1
app.database.redis.redis_client.expire.return_value = True

from app.main import app
from app.core import config
from app.database.models import UserInDB, UserRole
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import get_appliance_repository, get_subscription_repository, get_user_repository, get_report_repository
from app.dependencies.services import (
    get_agent_service, get_bill_service, get_challenge_service, get_conversation_service,
    get_saving_tip_service,
)
from app.dependencies.system import require_ai_enabled
from app.repositories.appliance import ApplianceRepository
from app.repositories.saving_tip import SavingTipRepository
from app.repositories.subscription import SubscriptionRepository
from app.repositories.user import UserRepository
from app.repositories.report import ReportRepository
from app.routers.subscriptions import get_subscription_service
from app.schemas.auth import User
from app.schemas.energy import ApplianceCreate, ApplianceUpdate
from app.schemas.subscription import DemoAction, DemoActivation, PlanCreate, PlanUpdate
from app.services.subscription_service import SubscriptionService, next_billing_date, MAX_DEMO_EVENTS
from app.services.report_service import ReportService
from app.services.appliance_service import ApplianceService
from app.services.replacement_service import ReplacementService

NOW = datetime(2026, 10, 31, 16, 0, tzinfo=timezone.utc)  # Nov 1 in the Philippines


@pytest.fixture
def setup():
    db = mongomock.MongoClient(tz_aware=True).watttipid_dev_subscriptions
    db.plans.create_index("code", unique=True)
    db.accounts.create_index("user_id", unique=True)
    users = UserRepository(db.users)
    for user_id, role, location in [("one", UserRole.USER, "Cebu"), ("two", UserRole.USER, "Cebu"), ("three", UserRole.USER, "Mandaue"), ("admin", UserRole.ADMIN, "Cebu")]:
        users.create_user(UserInDB(id=user_id, email=f"{user_id}@example.com", first_name="Demo", last_name=user_id,
            password="unused", role=role, barangay_city=location, created_at=NOW))
    actor = User(id="one", email="one@example.com", first_name="Demo", last_name="One", is_active=True,
                 barangay_city="Cebu", role=UserRole.USER, created_at=NOW)
    admin = actor.model_copy(update={"id": "admin", "role": UserRole.ADMIN})
    clock = {"now": NOW}
    repo = SubscriptionRepository(db.plans, db.accounts)
    service = SubscriptionService(repo, users, lambda: clock["now"])
    report_repo = ReportRepository(db.users, db.monthly, db.appliances, db.sessions, db.tips, subscription_accounts=db.accounts)
    reports = ReportService(report_repo, lambda: clock["now"])
    return db, service, reports, actor, admin, clock


def publish(service, admin, **values):
    return service.create_plan(admin, PlanCreate(**(dict(code="demo-standard", name="Synthetic Standard", monthly_price_centavos=9900,
        appliance_limit=15, included_features=["estimates", "bill_scanning"], is_published=True) | values)))


def activation(version=0, **values):
    return DemoActivation(**(dict(request_id=uuid4(), expected_version=version, plan_code="demo-standard",
        expected_plan_version=1, acknowledge_demo=True) | values))


def cancel_action(version, **values):
    return DemoAction(**(dict(request_id=uuid4(), expected_version=version, acknowledge_demo=True) | values))


def test_approved_tiers_switch_directly_and_sales_reconcile(setup, monkeypatch):
    _, service, reports, actor, admin, clock = setup
    publish(service, admin)
    monkeypatch.setattr(config, "DEMO_PLAN_LIMITS_ENABLED", True)
    assert [(p.code, p.monthly_price_centavos, p.appliance_limit) for p in service.plans()] == [
        ("free", 0, 10), ("standard", 9900, 25), ("premium", 19900, 50),
    ]
    assert service.state(actor.id).access_enforced is True
    standard = service.activate(actor, actor.id, activation(plan_code="standard", expected_plan_version=2))
    assert standard.state.current_plan.included_features == [
        "estimates", "bill_scanning", "savings_tips", "saved_chats", "savings_reports", "printable_guide",
    ]
    premium_request = activation(1, plan_code="premium", expected_plan_version=2)
    premium = service.activate(actor, actor.id, premium_request)
    assert premium.state.current_plan.appliance_limit == 50
    assert service.activate(actor, actor.id, premium_request).replayed
    sales = reports.build("subscription_income", "2026-11", "2026-11", None).totals
    assert sales["standard_sales_php"] == 99
    assert sales["standard_activations"] == 1
    assert sales["premium_sales_php"] == 199
    assert sales["premium_activations"] == 1
    assert sales["simulated_income_php"] == 298
    assert sales["real_income_php"] == 0
    clock["now"] = premium.state.period_end
    assert service.state(actor.id).current_plan.appliance_limit == 10


def test_plan_limits_guard_direct_api_and_keep_household_records_readable(setup, monkeypatch):
    db, service, _, actor, _, clock = setup
    clock["now"] = datetime.now(timezone.utc)
    monkeypatch.setattr(config, "DEMO_PLAN_LIMITS_ENABLED", True)
    appliances = ApplianceRepository(db.appliances)
    ApplianceService(appliances, SavingTipRepository(db.tips)).appliance_repo.collection.insert_one({
        "id": "my-tv", "user_id": actor.id, "name": "Living room TV", "category": "Entertainment",
        "wattage_watts": 100, "daily_usage_hours": 4, "quantity": 1, "is_active": True,
        "created_at": clock["now"], "updated_at": clock["now"],
    })
    empty_bill_service = MagicMock()
    empty_bill_service.list_bills.return_value = []
    empty_tip_service = MagicMock()
    empty_tip_service.get_user_tips.return_value = []
    empty_conversations = MagicMock()
    empty_conversations.list.return_value = []
    empty_challenges = MagicMock()
    empty_challenges.list.return_value = []

    async def current():
        return actor

    overrides = {
        get_current_user: current, get_subscription_repository: lambda: service.repo,
        get_user_repository: lambda: service.users, get_appliance_repository: lambda: appliances,
        get_subscription_service: lambda: service, get_bill_service: lambda: empty_bill_service,
        get_saving_tip_service: lambda: empty_tip_service,
        get_conversation_service: lambda: empty_conversations, get_challenge_service: lambda: empty_challenges,
        get_agent_service: lambda: MagicMock(), require_ai_enabled: lambda: None,
    }
    for provider, factory in overrides.items():
        monkeypatch.setitem(app.dependency_overrides, provider, factory)
    with TestClient(app) as client:
        assert client.get("/bills").status_code == 200
        assert client.get("/saving-tips").status_code == 200
        assert client.get("/bills/report-input").status_code == 403
        assert client.get("/saving-tips/guide-input").status_code == 403
        assert client.post("/agents/chat", json={"message": "Compare costs"}).status_code == 403
        assert client.post("/agents/chat/stream", json={"message": "Compare costs"}).status_code == 403
        assert client.post("/agents/conversations", json={}).status_code == 403
        assert client.post("/challenges", json={}).status_code == 403
        route = "/energy/appliances/my-tv/replacement-recommendations"
        assert client.get(route).status_code == 403

        service.activate(actor, actor.id, activation(plan_code="standard", expected_plan_version=2))
        assert client.get("/bills/report-input").status_code == 200
        assert client.get("/saving-tips/guide-input").status_code == 200
        assert client.get(route).status_code == 403
        service.activate(actor, actor.id, activation(1, plan_code="premium", expected_plan_version=2))
        response = client.get(route)
        assert response.status_code == 200
        item = response.json()[0]
        assert item["replacement_wattage_watts"] == 69
        assert item["monthly_savings_php"] == 46.50 and item["yearly_savings_php"] == 558
        assert item["source"]["source_url"].startswith("https://www.samsung.com/ph/")
        assert client.get(route.replace("my-tv", "foreign-tv")).status_code == 404
        assert not ReplacementService(appliances, service.users).recommendations(
            actor.id, "my-tv",
        )[0].purchase_cost_php
        service.cancel(actor, actor.id, cancel_action(2))
        assert client.get("/agents/conversations").status_code == 200
        assert client.get("/challenges").status_code == 200
        assert client.get("/bills").status_code == 200
        assert client.get(route).status_code == 403


def test_downgraded_appliance_cap_keeps_edits_and_removals_available(setup, monkeypatch):
    db, subscription, _, actor, _, clock = setup
    clock["now"] = datetime.now(timezone.utc)
    appliances = ApplianceRepository(db.appliances)
    service = ApplianceService(appliances, SavingTipRepository(db.tips), subscription.repo)
    # Mongomock has no driver sessions. Use its real collections and drive the
    # service's transaction callback without a replica set in this fixture.
    monkeypatch.setattr(subscription.repo, "serialize_appliance_creation",
                        lambda user, create: create(None, subscription.repo.get_account_state(user)))
    monkeypatch.setattr(config, "DEMO_PLAN_LIMITS_ENABLED", True)
    input_data = ApplianceCreate(name="Fan", category="Cooling", wattage_watts=70, daily_usage_hours=6, quantity=3)
    subscription.activate(actor, actor.id, activation(plan_code="standard", expected_plan_version=2))
    originals = [service.create_appliance(actor.id, input_data) for _ in range(11)]
    assert appliances.count_active(actor.id) == 11
    subscription.cancel(actor, actor.id, cancel_action(1))
    with pytest.raises(HTTPException, match="Free allows 10") as blocked:
        service.create_appliance(actor.id, input_data)
    assert blocked.value.status_code == 403
    assert service.update_appliance(actor.id, originals[0].id, ApplianceUpdate(name="Updated fan")).name == "Updated fan"
    service.delete_appliance(actor.id, originals[1].id)
    with pytest.raises(HTTPException, match="Free allows 10"):
        service.create_appliance(actor.id, input_data)
    service.delete_appliance(actor.id, originals[2].id)
    assert service.create_appliance(actor.id, input_data).quantity == 3
    assert appliances.count_active(actor.id) == 10


def test_empty_household_retains_existing_free_access_and_zero_income(setup):
    db, service, reports, actor, _, _ = setup
    state = service.state(actor.id)
    assert state.current_plan.code == "free" and state.access_enforced is False
    assert state.real_payments_enabled is False and state.version == 0
    assert db.accounts.count_documents({}) == 0
    report = reports.build("subscriptions", "2026-10", "2026-11", None)
    assert report.totals["households"] == 3  # excludes admin
    assert report.totals["monthly_run_rate_php"] == 0
    assert reports.build("subscription_income", "2026-10", "2026-11", None).totals["real_income_php"] == 0


def test_retry_returns_original_receipt_and_never_adds_another_payment(setup):
    db, service, reports, actor, admin, _ = setup
    publish(service, admin)
    data = activation()
    first = service.activate(actor, actor.id, data)
    second = service.activate(actor, actor.id, data)
    assert not first.replayed and second.replayed
    assert first.event == second.event
    assert second.event.amount_centavos == 9900
    assert db.accounts.find_one({"user_id": actor.id})["version"] == 1
    assert len(db.accounts.find_one({"user_id": actor.id})["events"]) == 1
    assert reports.build("subscription_income", "2026-11", "2026-11", None).totals["simulated_income_php"] == 99


def test_same_request_id_cannot_be_reused_for_another_action(setup):
    _, service, _, actor, admin, _ = setup
    publish(service, admin)
    data = activation()
    service.activate(actor, actor.id, data)
    with pytest.raises(HTTPException) as exc:
        service.cancel(actor, actor.id, cancel_action(1, request_id=data.request_id))
    assert exc.value.status_code == 409


def test_cancellation_expiry_and_manual_renewal_do_not_rewrite_history(setup):
    _, service, reports, actor, admin, clock = setup
    publish(service, admin)
    service.activate(actor, actor.id, activation())
    service.cancel(actor, actor.id, cancel_action(1))
    assert service.state(actor.id).status == "cancelled"
    assert service.state(actor.id).current_plan.code == "free"
    assert reports.build("subscription_income", "2026-11", "2026-11", None).totals["simulated_income_php"] == 99
    clock["now"] += timedelta(days=1)
    service.activate(actor, actor.id, activation(2))
    clock["now"] = service.state(actor.id).period_end
    assert service.state(actor.id).status == "expired"
    renewed = service.activate(actor, actor.id, activation(3))
    assert renewed.state.status == "active"
    assert len(service.history(actor.id, 0, 100).events) == 4


def test_month_end_and_leap_year_billing_dates():
    assert next_billing_date(datetime(2027, 1, 31, tzinfo=timezone.utc)).day == 28
    assert next_billing_date(datetime(2028, 1, 31, tzinfo=timezone.utc)).day == 29
    assert next_billing_date(datetime(2026, 12, 31, tzinfo=timezone.utc)).year == 2027
    # Jan 30 UTC is already Jan 31 locally: expiry must clamp to Feb 28 PH,
    # rather than accidentally granting through March 1 PH.
    assert next_billing_date(datetime(2027, 1, 30, 20, tzinfo=timezone.utc)) == datetime(2027, 2, 27, 20, tzinfo=timezone.utc)


def test_plan_changes_keep_old_price_and_require_reviewing_new_version(setup):
    _, service, reports, actor, admin, _ = setup
    publish(service, admin)
    service.activate(actor, actor.id, activation())
    service.update_plan(admin, "demo-standard", PlanUpdate(name="New name", monthly_price_centavos=19900, expected_version=1, is_published=True))
    assert service.state(actor.id).current_plan.name == "Synthetic Standard"
    assert service.state(actor.id).current_plan.monthly_price_centavos == 9900
    with pytest.raises(HTTPException) as exc:
        service.activate(admin, "two", activation())
    assert exc.value.status_code == 409
    service.activate(admin, "two", activation(expected_plan_version=2))
    snapshot = reports.build("subscriptions", "2026-11", "2026-11", "Cebu")
    assert len(snapshot.rows) == 2
    assert snapshot.totals["monthly_run_rate_php"] == 298
    assert reports.build("subscription_income", "2026-11", "2026-11", "Cebu").totals["simulated_income_php"] == 298


def test_draft_plan_hidden_withdrawal_keeps_existing_membership_and_replay(setup):
    _, service, _, actor, admin, _ = setup
    publish(service, admin, is_published=False)
    assert [p.code for p in service.plans()] == ["free"]
    assert len(service.plans(admin=True)) == 2
    with pytest.raises(HTTPException) as exc:
        service.activate(actor, actor.id, activation())
    assert exc.value.status_code == 404
    service.update_plan(admin, "demo-standard", PlanUpdate(name="Demo", monthly_price_centavos=9900, expected_version=1, is_published=True))
    data = activation(expected_plan_version=2)
    service.activate(actor, actor.id, data)
    service.update_plan(admin, "demo-standard", PlanUpdate(name="Hidden", monthly_price_centavos=10000, expected_version=2, is_published=False))
    assert service.state(actor.id).status == "active"
    assert service.activate(actor, actor.id, data).event.amount_centavos == 9900


def test_concurrent_activations_only_record_one_receipt(setup):
    db, service, _, actor, admin, _ = setup
    publish(service, admin)
    def attempt(data):
        try:
            return service.activate(actor, actor.id, data)
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [activation(), activation()]))
    assert len([r for r in results if r != 409]) == 1
    assert len(db.accounts.find_one({"user_id": actor.id})["events"]) == 1


def test_stale_cancel_cannot_overwrite_another_request(setup):
    _, service, _, actor, admin, _ = setup
    publish(service, admin)
    service.activate(actor, actor.id, activation())
    with pytest.raises(HTTPException) as exc:
        service.cancel(actor, actor.id, cancel_action(0))
    assert exc.value.status_code == 409 and service.state(actor.id).status == "active"


def test_reports_reconcile_by_location_and_philippine_month_without_real_income(setup):
    db, service, reports, actor, admin, clock = setup
    publish(service, admin, monthly_price_centavos=9901)
    clock["now"] = datetime(2026, 10, 31, 15, 59, 59, tzinfo=timezone.utc)
    service.activate(actor, "one", activation())
    clock["now"] = NOW
    service.activate(admin, "three", activation())
    # A stray record belonging to an admin must not enter any report.
    db.accounts.insert_one(dict(db.accounts.find_one({"user_id": "one"}), _id="stray", user_id="admin"))
    report = reports.build("subscription_income", "2026-10", "2026-11", None)
    assert [r["simulated_income_php"] for r in report.rows] == [99.01, 99.01]
    assert report.totals["simulated_income_php"] == 198.02
    assert report.totals["simulated_payments"] == 2
    assert report.totals["other_sales_php"] == 198.02
    assert report.totals["other_activations"] == 2
    assert sum(row["other_activations"] for row in report.rows) == 2
    assert report.totals["real_income_php"] == 0
    cebu = reports.build("subscription_income", "2026-10", "2026-11", "Cebu")
    assert cebu.totals["simulated_income_php"] == 99.01
    snapshot = reports.build("subscriptions", "2026-10", "2026-11", None)
    assert sum(r["households"] for r in snapshot.rows) == snapshot.totals["households"] == 3
    exported = list(csv.reader(io.StringIO(reports.to_csv(report))))
    assert exported[-1][2] == "198.02"


@pytest.mark.parametrize("values", [{"monthly_price_centavos": -1}, {"monthly_price_centavos": 99.5}, {"monthly_price_centavos": True}, {"name": "  "}, {"appliance_limit": 0}, {"included_features": ["unlimited_ai"]}, {"access_enforced": True}])
def test_invalid_plan_inputs(values):
    with pytest.raises(ValidationError):
        PlanCreate(**(dict(code="test-plan", name="Test", monthly_price_centavos=9900) | values))


def test_free_reserved_plan_conflicts_event_limit_and_admin_exclusion(setup):
    db, service, _, actor, admin, _ = setup
    with pytest.raises(HTTPException):
        publish(service, admin, code="free")
    publish(service, admin)
    with pytest.raises(HTTPException) as exc:
        publish(service, admin)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        service.activate(admin, admin.id, activation())
    assert exc.value.status_code == 404
    db.accounts.insert_one({"user_id": actor.id, "version": 0, "current": None, "events": [{"request_id": str(uuid4())}] * MAX_DEMO_EVENTS})
    with pytest.raises(HTTPException) as exc:
        service.activate(actor, actor.id, activation())
    assert exc.value.status_code == 409


def test_api_ownership_admin_permissions_acknowledgement_and_history(setup):
    _, service, reports, actor, admin, _ = setup
    publish(service, admin)
    holder = {"user": actor}
    async def current():
        return holder["user"]
    app.dependency_overrides[get_current_user] = current
    app.dependency_overrides[get_subscription_service] = lambda: service
    app.dependency_overrides[get_report_repository] = lambda: reports.repo
    try:
        with TestClient(app) as client:
            assert client.get('/subscriptions/me').json()['current_plan']['code'] == 'free'
            assert client.get('/admin/subscriptions/plans').status_code == 403
            assert client.get('/admin/reports/subscriptions').status_code == 403
            assert client.get('/admin/subscriptions/households/two/history').status_code == 403
            data = activation().model_dump(mode='json')
            assert client.post('/subscriptions/demo/activate', json=dict(data, acknowledge_demo=False)).status_code == 422
            assert client.post('/subscriptions/demo/activate', json=dict(data, user_id='two')).status_code == 422
            first = client.post('/subscriptions/demo/activate', json=data)
            assert first.status_code == 200 and first.json()['state']['access_enforced'] is False
            assert client.post('/subscriptions/demo/activate', json=data).json()['replayed'] is True
            assert 'actor_id' not in client.get('/subscriptions/history').json()['events'][0]
            assert client.get('/subscriptions/history?limit=101').status_code == 422
            holder['user'] = actor.model_copy(update={"id": "two"})
            assert client.get('/subscriptions/history').json()['total'] == 0
            assert client.post('/subscriptions/demo/cancel', json=cancel_action(0).model_dump(mode='json')).status_code == 409
            holder['user'] = admin
            assert client.get('/admin/subscriptions/households/one/history').json()['total'] == 1
            assert client.get('/admin/reports/subscription_income').status_code == 200
    finally:
        app.dependency_overrides.clear()
        pymongo.MongoClient = _original_mongo


def test_plan_names_are_safe_in_csv(setup):
    _, service, reports, actor, admin, _ = setup
    publish(service, admin, name='=HYPERLINK("https://example.com")')
    service.activate(actor, actor.id, activation())
    report = reports.build("subscriptions", "2026-11", "2026-11", None)
    cells = list(csv.reader(io.StringIO(reports.to_csv(report))))
    assert cells[1][1].startswith("'=")


def test_parallel_retries_of_same_request_commit_only_once(setup):
    db, service, _, actor, admin, _ = setup
    publish(service, admin)
    data = activation()
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(lambda _: service.activate(actor, actor.id, data), range(2)))
    assert sorted(r.replayed for r in receipts) == [False, True]
    assert db.accounts.find_one({"user_id": actor.id})["version"] == 1


def test_cancel_then_change_plan_preserves_both_simulated_charges(setup):
    _, service, reports, actor, admin, _ = setup
    publish(service, admin)
    publish(service, admin, code="demo-premium", name="Synthetic Premium", monthly_price_centavos=19900)
    service.activate(actor, actor.id, activation())
    with pytest.raises(HTTPException) as exc:
        service.activate(actor, actor.id, activation(1, plan_code="demo-premium"))
    assert exc.value.status_code == 409
    service.cancel(actor, actor.id, cancel_action(1))
    service.activate(actor, actor.id, activation(2, plan_code="demo-premium"))
    assert service.state(actor.id).current_plan.code == "demo-premium"
    income = reports.build("subscription_income", "2026-11", "2026-11", None)
    assert income.totals["simulated_income_php"] == 298
    assert income.totals["simulated_payments"] == 2


def test_expiry_reclassifies_subscriber_but_never_invents_a_renewal(setup):
    _, service, reports, actor, admin, clock = setup
    publish(service, admin)
    receipt = service.activate(actor, actor.id, activation())
    clock["now"] = receipt.state.period_end + timedelta(days=32)
    assert service.state(actor.id).status == "expired"
    snapshot = reports.build("subscriptions", "2026-11", "2026-12", None)
    assert snapshot.rows[0]["plan_code"] == "free"
    assert snapshot.rows[0]["households"] == 3
    assert reports.build("subscription_income", "2026-12", "2026-12", None).totals["simulated_income_php"] == 0


def test_suspended_missing_and_foreign_households_cannot_be_activated(setup):
    db, service, _, actor, admin, _ = setup
    publish(service, admin)
    for user_id, expected in [("missing", 404), ("two", 404)]:
        with pytest.raises(HTTPException) as exc:
            service.activate(actor, user_id, activation())
        assert exc.value.status_code == expected
    db.users.update_one({"id": actor.id}, {"$set": {"is_active": False}})
    with pytest.raises(HTTPException) as exc:
        service.activate(admin, actor.id, activation())
    assert exc.value.status_code == 403
    assert service.state(actor.id).status == "free"  # admin can inspect, not activate


def test_lost_compare_and_set_does_not_record_a_payment(setup, monkeypatch):
    db, service, reports, actor, admin, _ = setup
    publish(service, admin)
    monkeypatch.setattr(service.repo, "append_event", lambda *args: False)
    with pytest.raises(HTTPException) as exc:
        service.activate(actor, actor.id, activation())
    assert exc.value.status_code == 409
    assert db.accounts.find_one({"user_id": actor.id})["events"] == []
    assert reports.build("subscription_income", "2026-11", "2026-11", None).totals["simulated_income_php"] == 0


def test_plan_updates_require_admin_and_fresh_version(setup):
    _, service, _, actor, admin, _ = setup
    publish(service, admin)
    update = PlanUpdate(name="Revised", monthly_price_centavos=10000, expected_version=1)
    with pytest.raises(HTTPException) as exc:
        service.update_plan(actor, "demo-standard", update)
    assert exc.value.status_code == 403
    assert service.update_plan(admin, "demo-standard", update).version == 2
    with pytest.raises(HTTPException) as exc:
        service.update_plan(admin, "demo-standard", update)
    assert exc.value.status_code == 409


def test_zero_price_plan_does_not_become_income_and_history_is_paginated(setup):
    _, service, reports, actor, admin, _ = setup
    publish(service, admin, monthly_price_centavos=0)
    service.activate(actor, actor.id, activation())
    service.cancel(actor, actor.id, cancel_action(1))
    assert reports.build("subscription_income", "2026-11", "2026-11", None).totals["simulated_payments"] == 0
    history = service.history(actor.id, 1, 1)
    assert history.total == 2 and len(history.events) == 1
    assert history.events[0].kind == "activation"


def test_deleting_household_removes_its_demo_ledger(setup):
    db, service, reports, actor, admin, _ = setup
    from app.services.admin_user_service import AdminUserService
    publish(service, admin)
    service.activate(actor, actor.id, activation())
    management = AdminUserService(service.users, *[MagicMock() for _ in range(8)], subscription_repo=service.repo)
    asyncio.run(management.delete_user(admin, actor.id))
    assert db.accounts.find_one({"user_id": actor.id}) is None
    assert reports.build("subscription_income", "2026-11", "2026-11", None).totals["simulated_income_php"] == 0


def test_subscription_repository_restores_utc_for_default_mongo_codec():
    # Real MongoClient defaults to naive UTC. The previous fixture's tz_aware=True
    # hid this: first responses were aware but stored/replayed receipts were not.
    db = mongomock.MongoClient(tz_aware=False).watttipid_dev_utc_receipts
    db.plans.create_index("code", unique=True)
    db.accounts.create_index("user_id", unique=True)
    users = UserRepository(db.users)
    users.create_user(UserInDB(id="one", email="one@example.com", first_name="Demo", last_name="UTC"))
    actor = User(id="one", email="one@example.com", first_name="Demo", last_name="UTC", is_active=True,
                 barangay_city="Test", created_at=NOW)
    admin = actor.model_copy(update={"id": "admin", "role": UserRole.ADMIN})
    repo = SubscriptionRepository(db.plans, db.accounts)
    service = SubscriptionService(repo, users, lambda: NOW)
    publish(service, admin)
    data = activation()
    first = service.activate(actor, actor.id, data)
    assert db.accounts.find_one({"user_id": actor.id})["events"][0]["created_at"].tzinfo is None
    assert repo.get_plan("demo-standard")["created_at"].tzinfo is not None
    for receipt in [first, service.activate(actor, actor.id, data)]:
        for stamp in [receipt.event.created_at, receipt.event.period_start, receipt.event.period_end, receipt.state.period_end]:
            assert stamp.tzinfo is not None and stamp.utcoffset() == timedelta(0)
        assert receipt.event.created_at == NOW
    history = service.history(actor.id, 0, 20)
    assert history.events[0].created_at == NOW
    assert history.events[0].period_start.tzinfo is not None
    assert service.state(actor.id).period_end.tzinfo is not None
    service.cancel(actor, actor.id, cancel_action(1))
    assert all(event.created_at.tzinfo is not None for event in service.history(actor.id, 0, 20).events)
