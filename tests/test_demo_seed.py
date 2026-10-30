"""Development fixtures can be reproduced without touching existing data."""

from datetime import datetime, timezone
from unittest.mock import patch
import mongomock
import pytest
from app.scripts.seed_demo import seed_demo, validate_target


@pytest.mark.parametrize("url,database", [
    ("mongodb+srv://cluster.example", "watttipid_dev_demo"),
    ("mongodb://example.com", "watttipid_dev_demo"),
    ("mongodb://127.0.0.1:27017", "production"),
    ("mongodb://127.0.0.1:27017", "watttipid_dev_"),
])
def test_demo_seed_refuses_nonlocal_or_nondevelopment_targets(url, database):
    with pytest.raises(ValueError):
        validate_target(url, database)


def test_demo_fixture_has_two_private_households_admin_and_distinct_periods():
    validate_target("mongodb://127.0.0.1:27017", "watttipid_dev_demo")
    db = mongomock.MongoClient().watttipid_dev_demo
    # Do not spend password hashing time testing the fixture's data shape.
    with patch("app.core.security.hash_password", return_value="synthetic-hash"):
        result = seed_demo(db, "local-test-password", datetime(2026, 10, 27, tzinfo=timezone.utc))
        assert result == dict(users=3, appliances=10, bills=4, monthly_energy=4)
        household_ids = list(db.users.distinct("id", {"role": "user"}))
        assert len(household_ids) == 2
        for owner in household_ids:
            assert db.appliances.count_documents({"user_id": owner}) == 5
            assert db.bills.count_documents({"user_id": owner}) == 2
            assert len(db.bills.distinct("billing_month", {"user_id": owner})) == 2
        admin_id = db.users.find_one({"role": "admin"})["id"]
        assert db.bills.count_documents({"user_id": admin_id}) == 0
        # Idempotent: keep local edits and passwords on reruns.
        db.users.update_one({"role": "admin"}, {"$set": {"password": "changed-locally"}})
        assert seed_demo(db, "another-local-password", datetime(2026, 10, 27, tzinfo=timezone.utc)) == dict(users=0, appliances=0, bills=0, monthly_energy=0)
        assert db.users.find_one({"role": "admin"})["password"] == "changed-locally"


def test_seed_does_not_accept_an_arbitrary_database_object():
    with pytest.raises(ValueError, match="non-development"):
        seed_demo(mongomock.MongoClient().real_accounts, "local-test-password")


def test_seeded_accounts_can_sign_in_and_see_separate_bill_records():
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    with patch("pymongo.MongoClient"), patch("redis.asyncio.from_url", return_value=AsyncMock()):
        from app.main import app
        from app.database import redis as redis_module
    from app.dependencies.repositories import (get_user_repository, get_refresh_token_repository,
        get_bill_repository, get_monthly_energy_repository, get_system_settings_repository)
    from app.repositories.user import UserRepository
    from app.repositories.refresh_token import RefreshTokenRepository
    from app.repositories.bill import BillRepository
    from app.repositories.monthly_energy import MonthlyEnergyRepository
    from app.repositories.system_settings import SystemSettingsRepository

    db = mongomock.MongoClient().watttipid_dev_login_check
    password = "synthetic-local-password-only"
    seed_demo(db, password)
    old = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    app.dependency_overrides[get_user_repository] = lambda: UserRepository(db.users)
    app.dependency_overrides[get_refresh_token_repository] = lambda: RefreshTokenRepository(db.refresh_tokens)
    app.dependency_overrides[get_bill_repository] = lambda: BillRepository(db.bills)
    app.dependency_overrides[get_monthly_energy_repository] = lambda: MonthlyEnergyRepository(db.monthly_energy, db.bills)
    app.dependency_overrides[get_system_settings_repository] = lambda: SystemSettingsRepository(db.settings)
    fake_redis = redis_module.redis_client
    assert isinstance(fake_redis, AsyncMock)
    fake_redis.get.return_value = None
    fake_redis.get.side_effect = None
    fake_redis.incr.return_value = 1
    try:
        for account, role in [("household.a", "user"), ("household.b", "user"), ("admin", "admin")]:
            with TestClient(app) as client:
                result = client.post("/auth/login", json={"email": f"demo.{account}@example.com", "password": password})
                assert result.status_code == 200, result.text
                assert client.get("/auth/me").json()["role"] == role
                rows = client.get("/bills").json()
                assert len(rows) == (0 if role == "admin" else 2)
                owner = db.users.find_one({"email": f"demo.{account}@example.com"})["id"]
                assert all(db.bills.find_one({"id": row["id"]})["user_id"] == owner for row in rows)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)
