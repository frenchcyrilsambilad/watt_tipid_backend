"""Bill correctness across real repositories/services and authenticated HTTP.

All data is synthetic. Mongo/Redis, extraction and external providers stay local.
"""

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
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pymongo.errors import ConnectionFailure

pymongo.MongoClient = MagicMock()
import app.database.redis
if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1

from app.main import app
from app.database.models import UserInDB
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_bill_service, get_dashboard_service
from app.dependencies.system import require_ai_enabled
from app.repositories.appliance import ApplianceRepository
from app.repositories.bill import BillRepository
from app.repositories.challenge import ChallengeRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.report import ReportRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.bill import BillCreate
from app.schemas.challenge import ChallengeStart, ChallengeComplete
from app.services.bill_extractor import BillReading
from app.services.bill_service import BillService
from app.services.challenge_service import ChallengeService, snapshot
from app.services.dashboard_service import DashboardService
from app.utils.recommendation_context import bill_basis

NOW = datetime(2026, 10, 27, 4, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(30)
BASE = dict(provider="Visayan Electric (VECO)", billing_period_start="2026-08-01",
            billing_period_end="2026-08-27", billing_days=26, kwh=260,
            amount_due_php=3900, due_date="2026-09-10", source="manual")


@pytest.fixture
def system():
    db = mongomock.MongoClient().bill_processing
    db.bills.create_index([("user_id", 1), ("billing_month", 1)], unique=True)
    db.monthly.create_index([("user_id", 1), ("month", 1)], unique=True)
    db.challenges.create_index([("user_id", 1), ("is_open", 1)], unique=True,
                               partialFilterExpression={"is_open": True})
    for ident in ("home-a", "home-b"):
        db.users.insert_one(UserInDB(id=ident, email=ident+"@example.com", first_name="Demo",
                                    last_name="Household").model_dump())
    user = User(id="home-a", email="home-a@example.com", first_name="Demo", last_name="Household",
                is_active=True, barangay_city="Cebu", created_at=NOW)
    bills, energy = BillRepository(db.bills), MonthlyEnergyRepository(db.monthly, db.bills)
    now = [NOW]
    reader = SimpleNamespace(read=AsyncMock(return_value=BillReading(is_electricity_bill=True,
        provider=BASE["provider"], billing_period_start=BASE["billing_period_start"],
        billing_period_end=BASE["billing_period_end"], billing_days=26, kwh_used=260,
        amount_due_php=3900, due_date=BASE["due_date"])))
    service = BillService(bills, energy, UserRepository(db.users), reader, lambda: now[0])
    dashboard = DashboardService(ApplianceRepository(db.appliances), energy, UserRepository(db.users))
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_bill_service] = lambda: service
    app.dependency_overrides[get_dashboard_service] = lambda: dashboard
    app.dependency_overrides[require_ai_enabled] = lambda: None
    with TestClient(app) as client:
        yield SimpleNamespace(db=db, user=user, reader=reader, bills=bills, energy=energy,
                              service=service, client=client, dashboard=dashboard, now=now)
    app.dependency_overrides.clear()
    app.dependency_overrides.update(old)


def save(s, **changes):
    response = s.client.post("/bills", json=BASE | changes)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize("field,value", [("kwh_used", float("inf")), ("kwh_used", float("nan")),
    ("kwh_used", -2), ("kwh_used", 100001), ("amount_due_php", float("inf")),
    ("amount_due_php", float("nan")), ("amount_due_php", -1), ("amount_due_php", 10000001)])
def test_bad_ocr_numbers_are_missing_instead_of_crashing_or_saving(system, field, value):
    s = system
    s.reader.read.return_value = s.reader.read.return_value.model_copy(update={field: value})
    response = s.client.post("/bills/extract", files={"file": ("bill.png", PNG, "image/png")})
    assert response.status_code == 200
    target = "kwh" if field == "kwh_used" else field
    assert response.json()[target] is None
    assert target in response.json()["missing_fields"]
    assert s.db.bills.count_documents({}) == 0


def test_ocr_flags_dates_and_day_count_that_need_correction(system):
    s = system
    s.reader.read.return_value = s.reader.read.return_value.model_copy(update={
        "billing_period_end": s.reader.read.return_value.billing_period_start,
        "due_date": s.reader.read.return_value.billing_period_start - timedelta(days=1)})
    result = s.service._to_extraction(s.user, s.reader.read.return_value)
    assert set(result.unclear_fields) >= {"billing_period_start", "billing_period_end", "billing_days", "due_date"}
    assert len(result.review_warnings) == 2


@pytest.mark.parametrize("changes", [{"due_date": "2026-08-10"}, {"billing_days": 29},
    {"kwh": -1}, {"amount_due_php": -1}, {"billing_period_end": "2026-11-01"},
    {"billing_period_end": "2026-07-31"}, {"billing_days": 0}])
def test_invalid_reviewed_bill_never_persists(system, changes):
    response = system.client.post("/bills", json=BASE | changes)
    assert response.status_code == 422
    assert system.db.bills.count_documents({}) == 0


@pytest.mark.parametrize("field,value", [("kwh", float("inf")), ("kwh", float("nan")),
    ("amount_due_php", float("inf")), ("amount_due_php", float("nan"))])
def test_reviewed_numbers_must_be_finite(field, value):
    with pytest.raises(ValidationError):
        BillCreate.model_validate(BASE | {field: value})


def test_printed_days_are_shared_by_bills_tips_and_challenges(system):
    s = system
    response = save(s)
    stored = s.bills.get_for_user(response["id"], s.user.id)
    assert response["period_days"] == response["billing_days"] == 26
    assert response["period_days_source"] == "printed"
    assert bill_basis(stored).period_days == 26
    assert bill_basis(stored).normalized_30_day_kwh == 300
    assert snapshot(stored)["days"] == 26
    assert snapshot(stored)["day_count_source"] == "printed"
    assert snapshot(stored)["kwh_per_day"] == 10


def test_legacy_day_count_does_not_change_silently(system):
    s = system
    response = save(s, billing_days=None)
    assert response["period_days"] == 27
    assert response["period_days_source"] == "date_range_inclusive"
    assert snapshot(s.bills.get_for_user(response["id"], s.user.id))["days"] == 27


def test_old_client_keeps_reviewed_days_until_explicitly_cleared_or_dates_change(system):
    s = system
    first = save(s)
    old_payload = {key: value for key, value in BASE.items() if key != "billing_days"}
    replay = s.client.post("/bills", json=old_payload)
    assert replay.status_code == 201 and replay.json()["id"] == first["id"]
    changed = s.client.post("/bills", json=old_payload | {"kwh": 270, "replace_existing": True})
    assert changed.json()["billing_days"] == 26
    assert save(s, kwh=270, billing_days=None, replace_existing=True)["period_days"] == 27


def test_future_ocr_period_is_flagged_for_review(system):
    s = system
    reading = s.reader.read.return_value.model_copy(update={
        "billing_period_start": s.now[0].date(), "billing_period_end": s.now[0].date()+timedelta(days=26),
        "due_date": s.now[0].date()+timedelta(days=40)})
    result = s.service._to_extraction(s.user, reading)
    assert "billing_period_end" in result.unclear_fields
    assert any("future" in message for message in result.review_warnings)


def test_exact_save_retries_keep_one_record_and_stable_times(system):
    s = system
    first = save(s)
    s.now[0] += timedelta(seconds=5)
    again = save(s)
    assert again == first
    assert s.db.bills.count_documents({}) == s.db.monthly.count_documents({}) == 1


def test_parallel_identical_submissions_are_one_bill(system):
    s = system
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: s.service.save_bill(s.user, BillCreate(**BASE)).id, range(8)))
    assert len(set(ids)) == 1
    assert s.db.bills.count_documents({}) == s.db.monthly.count_documents({}) == 1


def test_other_values_require_confirmation_and_stale_confirmation_is_rejected(system):
    s = system
    first = save(s)
    assert s.client.post("/bills", json=BASE | {"kwh": 270}).status_code == 409
    edited = save(s, kwh=270, replace_existing=True, expected_bill_id=first["id"],
                  expected_updated_at=first["updated_at"])
    assert edited["id"] == first["id"] and edited["updated_at"] != first["updated_at"]
    response = s.client.post("/bills", json=BASE | {"kwh": 280, "replace_existing": True,
                                                  "expected_updated_at": first["updated_at"]})
    assert response.status_code == 409
    assert s.bills.get_for_user(first["id"], s.user.id).kwh == 270


def test_confirmed_replacement_can_be_retried_with_its_original_expected_version(system):
    s = system
    first = save(s)
    request = dict(kwh=270, replace_existing=True, expected_bill_id=first["id"],
                   expected_updated_at=first["updated_at"])
    assert save(s, **request) == save(s, **request)


def test_compare_and_swap_refuses_a_racing_replacement(system, monkeypatch):
    s = system
    first = save(s)
    monkeypatch.setattr(s.bills, "replace", MagicMock(return_value=False))
    assert s.client.post("/bills", json=BASE | {"kwh": 290, "replace_existing": True}).status_code == 409
    assert s.bills.get_for_user(first["id"], s.user.id).kwh == 260


def test_failed_snapshot_sync_can_be_repaired_by_an_exact_retry(system, monkeypatch):
    s = system
    writer = s.energy.upsert_trend
    monkeypatch.setattr(s.energy, "upsert_trend", MagicMock(side_effect=ConnectionFailure("synthetic")))
    first = save(s)
    monkeypatch.setattr(s.energy, "upsert_trend", writer)
    again = save(s)
    assert again["id"] == first["id"] and not again["history_sync_pending"]
    assert s.db.monthly.find_one({"month": "2026-08"})["kwh"] == 260


def test_an_old_snapshot_writer_cannot_overwrite_a_newer_one(system, monkeypatch):
    s = system
    first = save(s)
    old = s.bills.get_for_user(first["id"], s.user.id).model_dump()
    save(s, kwh=300, replace_existing=True)
    monkeypatch.setattr(s.energy, "_saved_bill", lambda *_: old)
    assert not s.service._sync_history(s.bills.get_for_user(first["id"], s.user.id))
    assert s.db.monthly.find_one({"month": "2026-08"})["kwh"] == 300


def test_a_delayed_snapshot_cannot_undo_a_manual_edit_after_bill_deletion(system):
    s = system
    first = save(s)
    old = s.bills.get_for_user(first["id"], s.user.id)
    s.client.delete("/bills/"+first["id"])
    s.energy.upsert_trend(s.user.id, "2026-08", 190, 2800)
    assert not s.service._sync_history(old)
    assert s.energy.get_trend(s.user.id, "2026-08").kwh == 190


def test_replace_cannot_recreate_a_bill_deleted_since_confirmation(system):
    s = system
    first = save(s)
    assert s.client.delete("/bills/"+first["id"]).status_code == 200
    response = s.client.post("/bills", json=BASE | {"replace_existing": True,
                                                   "expected_bill_id": first["id"]})
    assert response.status_code == 409
    assert s.db.bills.count_documents({}) == 0


def test_chart_sync_outage_does_not_lose_the_bill_or_change_read_totals(system, monkeypatch):
    s = system
    monkeypatch.setattr(s.energy, "upsert_trend", MagicMock(side_effect=ConnectionFailure("synthetic")))
    response = save(s)
    assert response["history_sync_pending"]
    assert s.db.bills.count_documents({}) == 1 and s.db.monthly.count_documents({}) == 0
    assert s.energy.get_trend(s.user.id, "2026-08").kwh == 260
    trend = next(t for t in s.dashboard.get_dashboard_summary(s.user.id).monthly_trend if t.month == "2026-08")
    assert (trend.kwh, trend.cost) == (260, 3900)
    reports = ReportRepository(s.db.users, s.db.monthly, s.db.appliances, s.db.sessions, s.db.tips, s.db.bills)
    assert reports.list_monthly_energy([s.user.id], "2026-08", "2026-08") == [
        {"user_id": s.user.id, "month": "2026-08", "kwh": 260, "cost_php": 3900}]


def test_saved_bill_wins_over_stale_chart_copy_without_double_counting(system):
    s = system
    first = save(s)
    s.db.monthly.update_one({"month": "2026-08"}, {"$set": {"kwh": 99999, "cost_php": 99999}})
    rows = s.energy.get_user_trends(s.user.id)
    assert len(rows) == 1 and rows[0].kwh == 260 and rows[0].source_bill_id == first["id"]
    s.db.bills.insert_one(s.bills.get_for_user(first["id"], s.user.id).model_copy(
        update={"id": str(uuid4()), "user_id": "home-b", "kwh": 88000}).model_dump())
    assert s.energy.get_user_trends(s.user.id)[0].kwh == 260


def test_chart_edits_and_deletes_cannot_disagree_with_a_saved_bill(system):
    s = system
    save(s)
    with pytest.raises(HTTPException) as error:
        s.energy.upsert_trend(s.user.id, "2026-08", 99, 900)
    assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        s.energy.delete_trend(s.user.id, "2026-08")
    assert error.value.status_code == 409


def test_delete_retains_history_but_removes_bill_from_comparisons(system):
    s = system
    first = save(s)
    assert s.client.delete("/bills/"+first["id"]).status_code == 200
    assert s.client.get("/bills").json() == []
    assert s.energy.get_trend(s.user.id, "2026-08").kwh == 260
    assert not s.energy.get_trend(s.user.id, "2026-08").is_bill_linked
    # This is now an independent retained snapshot, editable through history.
    s.energy.upsert_trend(s.user.id, "2026-08", 200, 2800)
    assert s.energy.get_trend(s.user.id, "2026-08").kwh == 200


def test_history_outage_keeps_bill_when_deletion_cannot_preserve_snapshot(system, monkeypatch):
    s = system
    first = save(s)
    monkeypatch.setattr(s.energy, "upsert_trend", MagicMock(side_effect=ConnectionFailure("synthetic")))
    assert s.client.delete("/bills/"+first["id"]).status_code == 503
    assert s.bills.get_for_user(first["id"], s.user.id) is not None


def test_other_household_bill_cannot_be_deleted_or_replaced(system):
    s = system
    first = save(s)
    s.user.id = "home-b"
    assert s.client.delete("/bills/"+first["id"]).status_code == 404
    assert s.client.post("/bills", json=BASE | {"replace_existing": True,
                                                "expected_bill_id": first["id"]}).status_code == 409
    assert s.bills.get_for_user(first["id"], "home-a") is not None


def test_challenge_baseline_remains_frozen_after_bill_correction_or_deletion(system):
    s = system
    first = save(s)
    service = ChallengeService(ChallengeRepository(s.db.challenges), s.bills, lambda: s.now[0])
    started = service.start(s.user.id, ChallengeStart(baseline_bill_id=first["id"],
        request_id=str(uuid4()), goal_reduction_percent=10))
    save(s, kwh=520, replace_existing=True)
    assert s.client.delete("/bills/"+first["id"]).status_code == 200
    loaded = service.get(s.user.id, started.id)
    assert loaded.baseline.kwh == 260 and loaded.baseline.days == 26
    assert loaded.baseline.day_count_source == "printed"
    s.now[0] += timedelta(days=32)
    after = save(s, billing_period_start="2026-11-01", billing_period_end="2026-11-27",
                 billing_days=26, kwh=208, amount_due_php=3200, due_date="2026-12-10")
    result = service.complete(s.user.id, started.id, ChallengeComplete(follow_up_bill_id=after["id"]))
    assert result.result.daily_reduction_percent == 20
    assert result.baseline.kwh == 260


def test_admin_correction_updates_the_canonical_bill_and_read_models(system):
    from app.schemas.admin_household import AdminMonthlyEnergyUpdate
    from app.services.admin_household_service import AdminHouseholdService
    s = system
    first = save(s)
    audit = MagicMock()
    service = AdminHouseholdService(UserRepository(s.db.users), s.energy, MagicMock(), s.dashboard, audit, s.service)
    admin = s.user.model_copy(update={"id": "demo-admin", "role": "admin"})
    updated = service.update_month(admin, s.user.id, "2026-08", AdminMonthlyEnergyUpdate(kwh=240, cost_php=3500))
    bill = s.bills.get_for_user(first["id"], s.user.id)
    assert updated.kwh == bill.kwh == 240
    assert updated.cost_php == bill.amount_due_php == 3500
    assert bill.billing_days == 26 and updated.is_bill_linked
    audit.record.assert_called_once()


def test_zero_bill_price_stays_zero_when_admin_changes_only_kwh(system):
    from app.schemas.admin_household import AdminMonthlyEnergyUpdate
    from app.services.admin_household_service import AdminHouseholdService
    s = system
    save(s, amount_due_php=0)
    service = AdminHouseholdService(UserRepository(s.db.users), s.energy, MagicMock(), s.dashboard, MagicMock(), s.service)
    updated = service.update_month(s.user, s.user.id, "2026-08", AdminMonthlyEnergyUpdate(kwh=240))
    assert updated.cost_php == 0


def test_admin_gets_a_review_error_for_invalid_legacy_bill_dates(system):
    from app.schemas.admin_household import AdminMonthlyEnergyUpdate
    from app.services.admin_household_service import AdminHouseholdService
    s = system
    first = save(s)
    s.db.bills.update_one({"id": first["id"]}, {"$set": {"due_date": "2026-08-10"}})
    service = AdminHouseholdService(UserRepository(s.db.users), s.energy, MagicMock(), s.dashboard, MagicMock(), s.service)
    with pytest.raises(HTTPException) as error:
        service.update_month(s.user, s.user.id, "2026-08", AdminMonthlyEnergyUpdate(kwh=240))
    assert error.value.status_code == 422
    assert s.bills.get_for_user(first["id"], s.user.id).kwh == 260
