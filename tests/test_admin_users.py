"""
Tests for admin roles, suspension enforcement and admin user management endpoints
"""

# pylint: disable=wrong-import-position

from datetime import datetime, timezone, timedelta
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

redis_client = app.database.redis.redis_client

from app.main import app
from app.dependencies.auth import get_current_user
from app.schemas.auth import User
from app.database.models import UserInDB, UserRole, RefreshTokenInDB
from app.core.security import hash_password, create_access_token, hash_token
from app.repositories.user import UserRepository

from app.dependencies.repositories import (
    get_user_repository,
    get_refresh_token_repository,
    get_appliance_repository,
    get_monthly_energy_repository,
    get_saving_tip_repository,
    get_saving_tip_session_repository,
)

mock_user_repo = MagicMock()
mock_token_repo = MagicMock()
mock_appliance_repo = MagicMock()
mock_energy_repo = MagicMock()
mock_tip_repo = MagicMock()
mock_session_repo = MagicMock()

ADMIN_ID = "admin-uuid"
HOUSEHOLD_ID = "household-uuid"
PASSWORD = "ValidPassword123!"

admin_user = User(
    id=ADMIN_ID,
    email="admin@watttipid.ph",
    first_name="Ana",
    last_name="Reyes",
    is_active=True,
    role=UserRole.ADMIN,
    barangay_city="Cebu City",
    created_at=datetime.now(timezone.utc),
)

household_user = User(
    id=HOUSEHOLD_ID,
    email="maria@watttipid.ph",
    first_name="Maria",
    last_name="Santos",
    is_active=True,
    barangay_city="Cebu City",
    created_at=datetime.now(timezone.utc),
)


def make_user_db(**overrides) -> UserInDB:
    """Build a household UserInDB with optional field overrides"""
    fields = {
        "id": HOUSEHOLD_ID,
        "email": "maria@watttipid.ph",
        "password": hash_password(PASSWORD),
        "first_name": "Maria",
        "last_name": "Santos",
        "barangay_city": "Cebu City",
    }
    fields.update(overrides)
    return UserInDB(**fields)


current_user_holder = {"user": admin_user}


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


@pytest.fixture(autouse=True)
def setup_overrides():
    """Set overrides and reset mock calls before each test execution"""
    app.dependency_overrides[get_user_repository] = lambda: mock_user_repo
    app.dependency_overrides[get_refresh_token_repository] = lambda: mock_token_repo
    app.dependency_overrides[get_appliance_repository] = lambda: mock_appliance_repo
    app.dependency_overrides[get_monthly_energy_repository] = lambda: mock_energy_repo
    app.dependency_overrides[get_saving_tip_repository] = lambda: mock_tip_repo
    app.dependency_overrides[get_saving_tip_session_repository] = (
        lambda: mock_session_repo
    )
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = admin_user

    for repo in (
        mock_user_repo,
        mock_token_repo,
        mock_appliance_repo,
        mock_energy_repo,
        mock_tip_repo,
        mock_session_repo,
    ):
        repo.reset_mock(return_value=True, side_effect=True)
    mock_user_repo.build_admin_filter.side_effect = UserRepository.build_admin_filter

    redis_client.get.side_effect = None
    redis_client.get.return_value = None
    redis_client.get.reset_mock()
    redis_client.delete.reset_mock()
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_admin_cannot_save_whitespace_only_names(field):
    payload = {"email": "new@example.com", "password": PASSWORD,
               "first_name": "Test", "last_name": "User", field: "   "}
    assert client.post("/admin/users", json=payload).status_code == 422
    assert client.put("/admin/users/household-uuid", json={field: "   "}).status_code == 422
    mock_user_repo.create_user.assert_not_called()
    mock_user_repo.update_fields.assert_not_called()


# --- Role enforcement -------------------------------------------------------


def test_household_user_cannot_call_admin_endpoints():
    """A household account gets 403 on every admin route"""
    current_user_holder["user"] = household_user

    assert client.get("/admin/users").status_code == 403
    assert client.get("/admin/users/summary").status_code == 403
    assert client.post("/admin/users", json={}).status_code == 403
    assert client.delete(f"/admin/users/{ADMIN_ID}").status_code == 403
    mock_user_repo.list_users.assert_not_called()
    mock_user_repo.delete_user.assert_not_called()


def test_unauthenticated_request_is_rejected():
    """Without an access token cookie the admin API returns 401"""
    app.dependency_overrides.pop(get_current_user)

    response = client.get("/admin/users")

    assert response.status_code == 401


def test_suspended_user_is_blocked_on_every_request():
    """The real get_current_user rejects a suspended account even with a valid token"""
    app.dependency_overrides.pop(get_current_user)
    suspended = household_user.model_copy(update={"is_active": False})
    redis_client.get.return_value = suspended.model_dump_json()

    response = client.get(
        "/auth/me", cookies={"access_token": create_access_token(HOUSEHOLD_ID)}
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "This account has been suspended"


def test_me_returns_role():
    """/auth/me includes the role so the frontend can show the admin area"""
    response = client.get("/auth/me")

    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_login_rejects_suspended_account():
    """A suspended account can't sign in even with the right password"""
    mock_user_repo.get_by_email.return_value = make_user_db(is_active=False)

    response = client.post(
        "/auth/login", json={"email": "maria@watttipid.ph", "password": PASSWORD}
    )

    assert response.status_code == 403
    mock_token_repo.create_token.assert_not_called()


def test_login_returns_role():
    """Login responses carry the account role"""
    mock_user_repo.get_by_email.return_value = make_user_db(role=UserRole.ADMIN)

    response = client.post(
        "/auth/login", json={"email": "maria@watttipid.ph", "password": PASSWORD}
    )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_refresh_rejects_suspended_account():
    """Refreshing a session for a suspended account fails and revokes its tokens"""
    raw_token = "raw-refresh-token"
    mock_token_repo.get_by_hash.return_value = RefreshTokenInDB(
        id="token-1",
        user_id=HOUSEHOLD_ID,
        token_hash=hash_token(raw_token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        revoked=False,
        created_at=datetime.now(timezone.utc),
    )
    mock_user_repo.get_by_id.return_value = make_user_db(is_active=False)

    response = client.post("/auth/refresh", cookies={"refresh_token": raw_token})

    assert response.status_code == 401
    mock_token_repo.revoke_all_user_tokens.assert_called_once_with(HOUSEHOLD_ID)
    mock_token_repo.create_token.assert_not_called()


# --- Listing and summary ----------------------------------------------------


def test_list_users_hides_credentials_and_paginates():
    """The list never exposes password hashes and applies page offsets"""
    mock_user_repo.list_users.return_value = [
        make_user_db(google_id="google-sub-1"),
    ]
    mock_user_repo.count_users.return_value = 21

    response = client.get("/admin/users?page=2&page_size=10")

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 21
    assert data["page"] == 2
    item = data["items"][0]
    assert "password" not in item
    assert item["sign_in_methods"] == ["password", "google"]
    assert item["role"] == "user"
    mock_user_repo.list_users.assert_called_once_with({}, skip=10, limit=10)


def test_list_users_applies_filters():
    """Search, role and status filters become one MongoDB query"""
    mock_user_repo.list_users.return_value = []
    mock_user_repo.count_users.return_value = 0

    response = client.get("/admin/users?search=maria&role=user&status=suspended")

    assert response.status_code == 200
    query = mock_user_repo.list_users.call_args.args[0]
    assert query["role"] == {"$ne": "admin"}
    assert query["is_active"] is False
    assert {"email": {"$regex": "maria", "$options": "i"}} in query["$or"]


def test_list_users_rejects_oversized_page():
    """page_size is capped at 100"""
    assert client.get("/admin/users?page_size=500").status_code == 422


def test_build_admin_filter_escapes_search():
    """Search text is matched literally, not as a regular expression"""
    query = UserRepository.build_admin_filter(search="a.b*")

    assert query["$or"][0]["email"]["$regex"] == r"a\.b\*"


def test_summary_counts():
    """The dashboard summary reports totals from the repository"""
    mock_user_repo.count_users.side_effect = [10, 8, 2, 1, 3]

    response = client.get("/admin/users/summary")

    assert response.status_code == 200
    assert response.json() == {
        "total_users": 10,
        "active_users": 8,
        "suspended_users": 2,
        "admins": 1,
        "new_last_7_days": 3,
    }


# --- Create -----------------------------------------------------------------


def test_create_user_hashes_password():
    """Admins can create accounts; the stored password is hashed"""
    mock_user_repo.get_by_email.return_value = None

    response = client.post(
        "/admin/users",
        json={
            "email": "  NEW@watttipid.ph ",
            "password": PASSWORD,
            "first_name": " Jose ",
            "last_name": "Cruz",
            "barangay_city": "Mandaue City",
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "new@watttipid.ph"
    assert data["first_name"] == "Jose"
    assert data["role"] == "user"
    created = mock_user_repo.create_user.call_args.args[0]
    assert created.password != PASSWORD
    assert created.password.startswith("$2")


def test_create_user_rejects_duplicate_email():
    """Creating an account with a registered email fails"""
    mock_user_repo.get_by_email.return_value = make_user_db()

    response = client.post(
        "/admin/users",
        json={
            "email": "maria@watttipid.ph",
            "password": PASSWORD,
            "first_name": "Maria",
            "last_name": "Santos",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Email already registered"
    mock_user_repo.create_user.assert_not_called()


def test_create_user_rejects_weak_password():
    """Passwords follow the household registration rules"""
    response = client.post(
        "/admin/users",
        json={
            "email": "weak@watttipid.ph",
            "password": "password",
            "first_name": "Weak",
            "last_name": "Password",
        },
    )

    assert response.status_code == 422
    mock_user_repo.create_user.assert_not_called()


# --- Edit -------------------------------------------------------------------


def test_admin_cannot_change_own_role():
    """Admins can't demote themselves and lose access"""
    mock_user_repo.get_by_id.return_value = make_user_db(
        id=ADMIN_ID, role=UserRole.ADMIN
    )

    response = client.put(f"/admin/users/{ADMIN_ID}", json={"role": "user"})

    assert response.status_code == 400
    mock_user_repo.update_fields.assert_not_called()


def test_admin_can_promote_another_user():
    """Role changes persist and clear the cached session user"""
    mock_user_repo.get_by_id.side_effect = [
        make_user_db(),
        make_user_db(role=UserRole.ADMIN),
    ]

    response = client.put(f"/admin/users/{HOUSEHOLD_ID}", json={"role": "admin"})

    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    mock_user_repo.update_fields.assert_called_once_with(
        HOUSEHOLD_ID, {"role": "admin"}
    )
    redis_client.delete.assert_awaited_with(f"user:{HOUSEHOLD_ID}")


def test_edit_rejects_email_owned_by_another_account():
    """Changing email to one already in use fails"""
    mock_user_repo.get_by_id.return_value = make_user_db()
    mock_user_repo.get_by_email.return_value = make_user_db(id="someone-else")

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}", json={"email": "taken@watttipid.ph"}
    )

    assert response.status_code == 400
    mock_user_repo.update_fields.assert_not_called()


def test_edit_missing_user_returns_404():
    """Editing an unknown account returns 404"""
    mock_user_repo.get_by_id.return_value = None

    response = client.put("/admin/users/missing", json={"first_name": "X"})

    assert response.status_code == 404


# --- Suspend ----------------------------------------------------------------


def test_admin_cannot_suspend_self():
    """Admins can't suspend their own account"""
    response = client.put(f"/admin/users/{ADMIN_ID}/status", json={"is_active": False})

    assert response.status_code == 400
    mock_user_repo.update_fields.assert_not_called()


def test_suspend_revokes_sessions_and_clears_cache():
    """Suspending signs the user out everywhere right away"""
    mock_user_repo.get_by_id.side_effect = [
        make_user_db(),
        make_user_db(is_active=False),
    ]

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/status", json={"is_active": False}
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    mock_user_repo.update_fields.assert_called_once_with(
        HOUSEHOLD_ID, {"is_active": False}
    )
    mock_token_repo.revoke_all_user_tokens.assert_called_once_with(HOUSEHOLD_ID)
    redis_client.delete.assert_awaited_with(f"user:{HOUSEHOLD_ID}")


def test_reactivate_does_not_revoke_sessions():
    """Reactivating restores access without touching tokens"""
    mock_user_repo.get_by_id.side_effect = [
        make_user_db(is_active=False),
        make_user_db(),
    ]

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/status", json={"is_active": True}
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is True
    mock_token_repo.revoke_all_user_tokens.assert_not_called()


# --- Delete -----------------------------------------------------------------


def test_admin_cannot_delete_self():
    """Admins can't delete their own account"""
    response = client.delete(f"/admin/users/{ADMIN_ID}")

    assert response.status_code == 400
    mock_user_repo.delete_user.assert_not_called()


def test_delete_removes_user_and_household_records():
    """Deleting an account removes all of its records"""
    mock_user_repo.get_by_id.return_value = make_user_db()

    response = client.delete(f"/admin/users/{HOUSEHOLD_ID}")

    assert response.status_code == 200
    for repo in (
        mock_tip_repo,
        mock_session_repo,
        mock_appliance_repo,
        mock_energy_repo,
        mock_token_repo,
    ):
        repo.delete_all_by_user.assert_called_once_with(HOUSEHOLD_ID)
    mock_user_repo.delete_user.assert_called_once_with(HOUSEHOLD_ID)
    redis_client.delete.assert_awaited_with(f"user:{HOUSEHOLD_ID}")


def test_delete_missing_user_returns_404():
    """Deleting an unknown account returns 404 and removes nothing"""
    mock_user_repo.get_by_id.return_value = None

    response = client.delete("/admin/users/missing")

    assert response.status_code == 404
    mock_appliance_repo.delete_all_by_user.assert_not_called()
