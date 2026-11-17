"""Household API acceptance: persistence, strict validation and real session ownership."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from app.core.config import JWT_ALGORITHM, JWT_SECRET

# Repository imports initialize collection indexes; keep all test data local.
with patch("pymongo.MongoClient"):
    from app.routers.household import router
    from app.dependencies.repositories import get_user_repository
    from app.database.models import SystemSettingsInDB
    from app.repositories.user import UserRepository
    import app.dependencies.auth as auth
    import app.services.household_service as household_service


class MemoryUsers:
    def __init__(self):
        self.docs = {
            user_id: {
                "id": user_id, "email": f"{user_id}@example.com", "first_name": user_id,
                "last_name": "Test", "barangay_city": "Legacy location",
            }
            for user_id in ("household-a", "household-b")
        }

    def find_one(self, query):
        doc = self.docs.get(query.get("id"))
        return deepcopy(doc) if doc is not None else None

    def update_one(self, query, update):
        doc = self.docs.get(query.get("id"))
        if doc is None:
            return SimpleNamespace(matched_count=0)
        doc.update(deepcopy(update["$set"]))
        return SimpleNamespace(matched_count=1)


def token(user_id="household-a", expired=False):
    return jwt.encode(
        {"sub": user_id, "exp": datetime.now(timezone.utc) + timedelta(hours=-1 if expired else 1)},
        JWT_SECRET, algorithm=JWT_ALGORITHM,
    )


@pytest.fixture
def household_api(monkeypatch):
    collection = MemoryUsers()
    repository = UserRepository(collection)
    redis = AsyncMock()
    redis.get.return_value = None
    monkeypatch.setattr(auth, "load_settings", AsyncMock(return_value=SystemSettingsInDB()))
    monkeypatch.setattr(household_service, "redis_client", redis)
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_user_repository] = lambda: repository
    with TestClient(api) as client:
        client.cookies.set("access_token", token())
        yield client, collection, redis


@pytest.fixture
def valid_profile():
    return {
        "barangay": "  Kalubihan  ", "city": " Cebu City ", "home_type": "apartment",
        "member_count": 4, "electricity_provider_id": "visayan_electric",
        "electricity_provider_other_name": None,
    }


def test_legacy_account_can_create_reload_and_edit_household(household_api, valid_profile):
    client, collection, redis = household_api
    initial = client.get("/users/household")
    assert initial.status_code == 200
    assert initial.json()["profile"] is None
    assert initial.json()["registration_location"] == "Legacy location"
    assert {p["id"] for p in initial.json()["electricity_providers"]} == {"visayan_electric", "other"}

    saved = client.put("/users/household", json=valid_profile)
    assert saved.status_code == 200
    assert saved.json()["barangay"] == "Kalubihan"
    assert saved.json()["city"] == "Cebu City"
    assert saved.json()["updated_at"]
    # Read through the repository again, rather than accepting an echoed payload.
    assert client.get("/users/household").json()["profile"] == saved.json()
    assert collection.docs["household-a"]["barangay_city"] == "Kalubihan, Cebu City"
    redis.delete.assert_awaited_with("user:household-a")

    edits = {**valid_profile, "barangay": "Sambag I", "city": "Mandaue City",
             "home_type": "house", "member_count": 2,
             "electricity_provider_id": "other", "electricity_provider_other_name": " Test Provider "}
    changed = client.put("/users/household", json=edits)
    assert changed.status_code == 200
    reloaded = client.get("/users/household").json()["profile"]
    assert reloaded == changed.json()
    assert reloaded["home_type"] == "house"
    assert reloaded["member_count"] == 2
    assert reloaded["electricity_provider_other_name"] == "Test Provider"
    assert collection.docs["household-a"]["first_name"] == "household-a"


@pytest.mark.parametrize("field,value", [
    ("member_count", 0), ("member_count", -1), ("member_count", 1.5),
    ("member_count", True), ("member_count", "3"), ("member_count", 101),
    ("barangay", "   "), ("city", ""), ("city", "a" * 121),
    ("home_type", "invalid"), ("electricity_provider_id", "invalid"),
    ("electricity_provider_id", "other"),
    ("electricity_provider_other_name", "unexpected provider name"),
    ("user_id", "household-b"), ("household_id", "household-b"),
    ("updated_at", "2020-01-01T00:00:00Z"),
])
def test_invalid_input_never_changes_saved_data(household_api, valid_profile, field, value):
    client, collection, _ = household_api
    before = deepcopy(collection.docs)
    response = client.put("/users/household", json={**valid_profile, field: value})
    assert response.status_code == 422
    assert collection.docs == before


def test_owner_is_taken_from_real_session_not_request(household_api, valid_profile):
    client, collection, _ = household_api
    assert client.put("/users/household", json=valid_profile).status_code == 200
    a = deepcopy(collection.docs["household-a"])
    client.cookies.set("access_token", token("household-b"))
    assert client.get("/users/household?user_id=household-a").json()["profile"] is None
    b_payload = {**valid_profile, "barangay": "Banilad", "member_count": 1}
    assert client.put("/users/household?user_id=household-a", json=b_payload).status_code == 200
    assert collection.docs["household-a"] == a
    assert client.get("/users/household").json()["profile"]["barangay"] == "Banilad"
    assert client.get("/users/household/household-a").status_code == 404
    client.cookies.set("access_token", token())
    assert client.get("/users/household").json()["profile"]["barangay"] == "Kalubihan"


@pytest.mark.parametrize("access", [None, "invalid-token", "expired", "unknown"])
def test_no_valid_session_cannot_read_or_write(household_api, valid_profile, access):
    client, collection, _ = household_api
    before = deepcopy(collection.docs)
    client.cookies.clear()
    if access:
        value = token(expired=True) if access == "expired" else token("unknown-user") if access == "unknown" else access
        client.cookies.set("access_token", value)
    assert client.get("/users/household").status_code == 401
    assert client.put("/users/household", json=valid_profile).status_code == 401
    assert collection.docs == before


def test_failed_write_is_not_reported_as_saved(household_api, valid_profile, monkeypatch):
    client, collection, _ = household_api
    monkeypatch.setattr(collection, "update_one", lambda *_: SimpleNamespace(matched_count=0))
    assert client.put("/users/household", json=valid_profile).status_code == 404
    assert "household_profile" not in collection.docs["household-a"]
