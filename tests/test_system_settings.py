"""
Tests for admin system settings, security controls, status, backups and audit log
"""

# pylint: disable=wrong-import-position

import time
from datetime import date, datetime, timedelta, timezone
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

from jose import jwt
from app.main import app
import app.services.system_settings_service as system_module
from app.core import config
from app.core.security import hash_password
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_agent_service, get_saving_tip_service, get_saving_tip_generation_service
from app.dependencies.repositories import (
    get_system_settings_repository,
    get_audit_log_repository,
    get_refresh_token_repository,
    get_user_repository,
    get_content_item_repository,
)
from app.schemas.auth import User
from app.database.models import (
    AuditCategory,
    AuditLogInDB,
    ContentItemInDB,
    ContentType,
    SystemSettingsInDB,
    UserInDB,
    UserRole,
)

mock_settings_repo = MagicMock()
mock_audit_repo = MagicMock()
mock_token_repo = MagicMock()
mock_user_repo = MagicMock()
mock_content_repo = MagicMock()

NOW = datetime.now(timezone.utc)
admin_user = User(
    id="admin-uuid",
    email="admin@watttipid.ph",
    first_name="Ana",
    last_name="Reyes",
    is_active=True,
    role=UserRole.ADMIN,
    barangay_city="Cebu City",
    created_at=NOW,
)
household_user = admin_user.model_copy(
    update={"id": "household-uuid", "email": "maria@watttipid.ph", "role": UserRole.USER}
)
current_user_holder = {"user": admin_user}
redis_values: dict = {}


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


async def fake_redis_get(key):
    """Redis reads come from the per-test dictionary"""
    return redis_values.get(key)


def use_settings(**overrides) -> SystemSettingsInDB:
    """Make the repository return these settings"""
    settings = SystemSettingsInDB(**overrides)
    mock_settings_repo.get.return_value = settings
    return settings


@pytest.fixture(autouse=True)
def setup_overrides():
    """Set overrides and reset mocks before each test"""
    app.dependency_overrides[get_system_settings_repository] = lambda: mock_settings_repo
    app.dependency_overrides[get_audit_log_repository] = lambda: mock_audit_repo
    app.dependency_overrides[get_refresh_token_repository] = lambda: mock_token_repo
    app.dependency_overrides[get_user_repository] = lambda: mock_user_repo
    app.dependency_overrides[get_content_item_repository] = lambda: mock_content_repo
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = admin_user
    for repo in (mock_settings_repo, mock_audit_repo, mock_token_repo, mock_user_repo, mock_content_repo):
        repo.reset_mock(return_value=True, side_effect=True)
    mock_audit_repo.latest.return_value = None
    use_settings()
    redis_values.clear()
    redis_client.get.side_effect = fake_redis_get
    redis_client.delete.reset_mock()
    redis_client.incr.reset_mock()
    redis_client.incr.return_value = 1
    yield
    redis_client.get.side_effect = None
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


def get_with_cookies(path: str, cookies: dict):
    """A request from a fresh client, so cookies never carry over between requests"""
    fresh = TestClient(app)
    fresh.cookies.update(cookies)
    return fresh.get(path)


def token_for(user_id: str, issued_at: datetime) -> str:
    """An access token issued at a specific time"""
    return jwt.encode(
        {"sub": user_id, "exp": issued_at + timedelta(minutes=15), "iat": issued_at},
        config.JWT_SECRET,
        algorithm=config.JWT_ALGORITHM,
    )


def sign_in_for_real(user: User, issued_at: datetime = NOW) -> dict:
    """Use the real get_current_user with a stored user and a token"""
    app.dependency_overrides.pop(get_current_user)
    active_users = {
        item.id: UserInDB.model_validate(item, from_attributes=True)
        for item in (user, admin_user)
    }
    mock_user_repo.get_by_id.side_effect = active_users.get
    return {"access_token": token_for(user.id, issued_at)}


# --- Access and settings ----------------------------------------------------


def test_household_cannot_use_system_admin_routes():
    """Every /admin/system route is admin-only"""
    current_user_holder["user"] = household_user

    assert client.get("/admin/system/settings").status_code == 403
    assert client.put("/admin/system/settings", json={"maintenance_mode": True}).status_code == 403
    assert client.post("/admin/system/sign-out-everyone").status_code == 403
    assert client.get("/admin/system/overview").status_code == 403
    assert client.get("/admin/system/audit-logs").status_code == 403
    mock_settings_repo.update.assert_not_called()
    mock_token_repo.revoke_all_except_user.assert_not_called()


def test_public_status_needs_no_sign_in():
    """The household app reads maintenance and sign-up flags before login"""
    app.dependency_overrides.pop(get_current_user)
    use_settings(maintenance_mode=True, maintenance_message="Back at 5 PM", registration_open=False)

    response = client.get("/system/status")

    assert response.status_code == 200
    assert response.json() == {
        "maintenance_mode": True,
        "maintenance_message": "Back at 5 PM",
        "registration_open": False,
        "ai_features_enabled": True,
    }


def test_settings_reject_unknown_fields():
    """Settings can't be used to change roles or anything outside the list"""
    response = client.put(
        "/admin/system/settings", json={"registration_open": False, "role": "admin"}
    )

    assert response.status_code == 422
    mock_settings_repo.update.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        {"login_max_attempts": 2},
        {"login_max_attempts": 21},
        {"login_lockout_minutes": 0},
        {"maintenance_message": "   "},
    ],
)
def test_settings_validate_ranges(payload):
    """Out-of-range security values and blank messages are rejected"""
    assert client.put("/admin/system/settings", json=payload).status_code == 422
    mock_settings_repo.update.assert_not_called()


def test_settings_change_is_saved_logged_and_uncached():
    """Each changed setting is saved, logged in the right category, and the cache cleared"""
    response = client.put(
        "/admin/system/settings",
        json={"registration_open": False, "login_max_attempts": 7, "ai_features_enabled": True},
    )

    assert response.status_code == 200
    saved = mock_settings_repo.update.call_args.args[0]
    assert saved["registration_open"] is False
    assert saved["login_max_attempts"] == 7
    assert "ai_features_enabled" not in saved  # unchanged, so not saved or logged
    assert saved["updated_by"] == admin_user.id
    logged = {call.args[3]: call.args[1] for call in mock_audit_repo.record.call_args_list}
    assert logged == {
        "Closed new sign-ups": AuditCategory.SECURITY,
        "Set sign-in lockout to 7 failed attempts": AuditCategory.SECURITY,
    }
    redis_client.delete.assert_any_await(system_module.SETTINGS_CACHE_KEY)


def test_unchanged_settings_write_nothing():
    """Saving the same values doesn't write or log"""
    response = client.put("/admin/system/settings", json={"registration_open": True})

    assert response.status_code == 200
    mock_settings_repo.update.assert_not_called()
    mock_audit_repo.record.assert_not_called()


# --- Feature switches -------------------------------------------------------


def test_closed_registration_blocks_sign_up():
    """No new sign-ups while registration is closed"""
    app.dependency_overrides.pop(get_current_user)
    use_settings(registration_open=False)

    response = client.post(
        "/auth/register",
        json={
            "email": "new@watttipid.ph",
            "password": "ValidPassword123!",
            "first_name": "New",
            "last_name": "User",
            "barangay_city": "Cebu City",
        },
    )

    assert response.status_code == 403
    assert "closed" in response.json()["detail"]


def test_ai_switch_blocks_chat_and_tip_generation():
    """AI chat and AI analysis return 503 while AI features are off"""
    use_settings(ai_features_enabled=False)
    agent = MagicMock()
    tips = MagicMock()
    app.dependency_overrides[get_agent_service] = lambda: agent
    app.dependency_overrides[get_saving_tip_service] = lambda: tips
    app.dependency_overrides[get_saving_tip_generation_service] = lambda: tips

    chat = client.post("/agents/chat", json={"message": "Hi"})
    generate = client.post("/saving-tips/generate")

    assert chat.status_code == 503
    assert generate.status_code == 503
    agent.chat.assert_not_called()
    tips.start_household_analysis.assert_not_called()


def test_maintenance_blocks_households_but_not_admins():
    """Households get the maintenance message; admins and /auth keep working"""
    use_settings(maintenance_mode=True, maintenance_message="Back at 5 PM")
    cookies = sign_in_for_real(household_user)

    blocked = get_with_cookies("/energy/appliances", cookies)
    me = get_with_cookies("/auth/me", cookies)

    assert blocked.status_code == 503
    assert blocked.json()["detail"] == "Back at 5 PM"
    assert me.status_code == 200

    admin_cookies = {"access_token": token_for(admin_user.id, NOW)}
    assert get_with_cookies("/admin/system/settings", admin_cookies).status_code == 200


# --- Sign-in lockout ----------------------------------------------------------


def test_locked_account_cannot_sign_in():
    """After the maximum failures, sign-in is refused with the wait time"""
    use_settings(login_max_attempts=5, login_lockout_minutes=15)
    redis_values["login:failures:maria@watttipid.ph"] = "5"
    redis_client.ttl.return_value = 600

    response = client.post(
        "/auth/login", json={"email": "Maria@watttipid.ph", "password": "anything"}
    )

    assert response.status_code == 429
    assert "10 minutes" in response.json()["detail"]
    mock_user_repo.get_by_email.assert_not_called()


def test_failed_sign_in_is_counted_and_lock_is_logged():
    """Failures count toward the lock; reaching the limit is a security event"""
    use_settings(login_max_attempts=5, login_lockout_minutes=15)
    mock_user_repo.get_by_email.return_value = None
    redis_client.incr.return_value = 5

    response = client.post(
        "/auth/login", json={"email": "maria@watttipid.ph", "password": "wrong"}
    )

    assert response.status_code == 401
    redis_client.incr.assert_awaited_with("login:failures:maria@watttipid.ph")
    entry = mock_audit_repo.record.call_args.args
    assert entry[1] == AuditCategory.SECURITY
    assert entry[2] == "login.locked"


def test_successful_sign_in_clears_failures():
    """A correct password resets the failure count"""
    mock_user_repo.get_by_email.return_value = UserInDB(
        id="household-uuid",
        email="maria@watttipid.ph",
        password=hash_password("ValidPassword123!"),
        first_name="Maria",
        last_name="Santos",
    )

    response = client.post(
        "/auth/login", json={"email": "maria@watttipid.ph", "password": "ValidPassword123!"}
    )

    assert response.status_code == 200
    redis_client.delete.assert_any_await("login:failures:maria@watttipid.ph")


def test_lockout_can_be_turned_off():
    """With lockout off, failures aren't counted"""
    use_settings(login_lockout_enabled=False)
    mock_user_repo.get_by_email.return_value = None

    client.post("/auth/login", json={"email": "maria@watttipid.ph", "password": "wrong"})

    # The general rate limiter still counts requests; only the lockout counter must not move
    counted_keys = [call.args[0] for call in redis_client.incr.await_args_list]
    assert "login:failures:maria@watttipid.ph" not in counted_keys


# --- Sign everyone out ----------------------------------------------------------


def test_sign_out_everyone_revokes_other_sessions():
    """Everyone else's refresh tokens are revoked and a cutoff time is saved"""
    mock_token_repo.revoke_all_except_user.return_value = 12

    response = client.post("/admin/system/sign-out-everyone")

    assert response.status_code == 200
    assert response.json()["sessions_revoked"] == 12
    mock_token_repo.revoke_all_except_user.assert_called_once_with(admin_user.id)
    assert "sessions_revoked_before" in mock_settings_repo.update.call_args.args[0]
    assert mock_audit_repo.record.call_args.args[2] == "sessions.revoke_all"


def test_tokens_issued_before_cutoff_are_rejected():
    """Old access tokens stop working immediately; new ones still work"""
    cutoff = datetime.now(timezone.utc).replace(microsecond=0)
    use_settings(sessions_revoked_before=cutoff)

    old = sign_in_for_real(household_user, issued_at=cutoff - timedelta(minutes=5))
    assert get_with_cookies("/auth/me", old).status_code == 401

    fresh = {"access_token": token_for(household_user.id, cutoff + timedelta(seconds=1))}
    assert get_with_cookies("/auth/me", fresh).status_code == 200


# --- Overview, backups and audit log --------------------------------------------


def test_overview_masks_secrets(monkeypatch):
    """Integrations show configuration status without exposing secrets"""
    monkeypatch.setattr(config, "GEMINI_API_KEY", "AQ.supersecretvalue1234Om1w")
    monkeypatch.setattr(config, "SMTP_USER", "lance@gmail.com")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "app-password-xyz")
    monkeypatch.setattr(config, "JWT_SECRET", "jwt-secret-value")
    monkeypatch.setattr(config, "MONGODB_URL", "mongodb+srv://admin:pa55word@cluster0.abc.mongodb.net")

    response = client.get("/admin/system/overview")

    assert response.status_code == 200
    body = response.text
    for secret in ("supersecretvalue", "app-password-xyz", "jwt-secret-value", "pa55word", "lance@"):
        assert secret not in body
    integrations = {i["name"]: i for i in response.json()["integrations"]}
    assert "••••Om1w" in integrations["Gemini AI"]["detail"]
    assert integrations["Email (SMTP)"]["detail"].endswith("as l•••@gmail.com")
    services = {s["name"]: s for s in response.json()["services"]}
    assert "cluster0.abc.mongodb.net" in services["Database (MongoDB)"]["detail"]


def test_backup_in_future_is_rejected():
    """A backup can't be recorded for a future date"""
    response = client.post(
        "/admin/system/backups",
        json={"backed_up_on": (date.today() + timedelta(days=3)).isoformat(), "note": "mongodump"},
    )

    assert response.status_code == 400
    mock_audit_repo.record.assert_not_called()


def test_record_backup_updates_status():
    """Recording a backup logs it and becomes the latest backup status"""
    mock_audit_repo.latest.return_value = AuditLogInDB(
        id="log-1",
        category=AuditCategory.BACKUP,
        action="backup.recorded",
        summary="Backup taken on 2026-10-20: mongodump saved to team drive",
        actor_email=admin_user.email,
        target_id="2026-10-20",
    )

    response = client.post(
        "/admin/system/backups",
        json={"backed_up_on": "2026-10-20", "note": " mongodump saved to team drive "},
    )

    assert response.status_code == 201
    args, kwargs = mock_audit_repo.record.call_args
    assert args[1] == AuditCategory.BACKUP
    assert kwargs["target_id"] == "2026-10-20"
    assert response.json()["last_backup_on"] == "2026-10-20"
    assert response.json()["note"] == "mongodump saved to team drive"


def test_audit_log_lists_entries_by_category():
    """The log is paginated and filterable"""
    mock_audit_repo.list_entries.return_value = [
        AuditLogInDB(
            id="log-1",
            category=AuditCategory.ACCOUNTS,
            action="user.suspend",
            summary="Suspended maria@watttipid.ph",
            actor_email=admin_user.email,
        )
    ]
    mock_audit_repo.count.return_value = 26

    response = client.get("/admin/system/audit-logs?category=accounts&page=2&page_size=25")

    assert response.status_code == 200
    assert response.json()["total"] == 26
    assert response.json()["items"][0]["summary"] == "Suspended maria@watttipid.ph"
    mock_audit_repo.list_entries.assert_called_once_with(AuditCategory.ACCOUNTS, 25, 25)


def test_earlier_admin_actions_are_logged():
    """Admin actions from other modules land in the audit log"""
    mock_content_repo.get_by_id.return_value = ContentItemInDB(
        id="tip-1",
        type=ContentType.TIP,
        title="Clean your aircon filter",
        body="Every two weeks.",
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )

    response = client.delete("/admin/content/tip-1")

    assert response.status_code == 200
    args = mock_audit_repo.record.call_args.args
    assert args[0].id == admin_user.id
    assert args[1] == AuditCategory.CONTENT
    assert args[3] == 'Deleted tip "Clean your aircon filter"'


def test_token_includes_issue_time():
    """New access tokens carry iat so sessions can be cut off"""
    from app.core.security import create_access_token  # pylint: disable=import-outside-toplevel

    payload = jwt.decode(create_access_token("u-1"), config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM])

    assert abs(payload["iat"] - time.time()) < 5
