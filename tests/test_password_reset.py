"""Public recovery routes against real repositories with disposable test storage."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email import message_from_string
from threading import Barrier
from unittest.mock import AsyncMock, Mock, patch

import mongomock
import pytest
from fastapi.testclient import TestClient

with patch("pymongo.MongoClient"):
    from app.main import app

from app.core import security
from app.database.models import SystemSettingsInDB, UserInDB
from app.dependencies import auth as auth_dependency
from app.dependencies.repositories import get_user_repository
from app.dependencies.services import get_auth_service, get_system_settings_service
from app.middleware import rate_limit
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.user import UserRepository
from app.services import auth_service
from app.services.email_service import EmailService
from app.templates.email import get_password_reset_template


REQUEST = "/auth/password-reset/request"
CONFIRM = "/auth/password-reset/confirm"
EMAIL = "recovery@example.com"
OLD_PASSWORD = "OldPassword37!"
NEW_PASSWORD = "NewPassword38!"
CODE = "012345"


def confirmation(**overrides):
    return {
        "email": EMAIL, "code": CODE, "new_password": NEW_PASSWORD,
        "confirm_password": NEW_PASSWORD, **overrides,
    }


@pytest.fixture()
def recovery(monkeypatch):
    database = mongomock.MongoClient().test
    users = UserRepository(database.users)
    tokens = RefreshTokenRepository(database.refresh_tokens)
    mail = Mock()
    service = auth_service.AuthService(users, tokens, mail)
    settings = AsyncMock()
    counters = {}
    cooldowns = set()

    def allow_once(key, _value, *, ex, nx):
        if key in cooldowns:
            return False
        cooldowns.add(key)
        return True

    def increment(key):
        counters[key] = counters.get(key, 0) + 1
        return counters[key]

    monkeypatch.setattr(auth_service, "JWT_SECRET", "disposable-test-secret")
    monkeypatch.setattr(security, "JWT_SECRET", "disposable-test-secret")
    monkeypatch.setattr(auth_service.secrets, "randbelow", lambda limit: 12345)
    limits = AsyncMock()
    limits.set.side_effect = allow_once
    limits.incr.side_effect = increment
    monkeypatch.setattr(auth_service, "redis_client", limits)
    monkeypatch.setattr(rate_limit, "redis_client", AsyncMock(incr=AsyncMock(return_value=1)))
    monkeypatch.setattr(auth_dependency, "load_settings", AsyncMock(return_value=SystemSettingsInDB()))
    monkeypatch.setitem(app.dependency_overrides, get_auth_service, lambda: service)
    monkeypatch.setitem(app.dependency_overrides, get_system_settings_service, lambda: settings)
    monkeypatch.setitem(app.dependency_overrides, get_user_repository, lambda: users)
    user_doc = UserInDB(
        id="recovery-user",
        email=EMAIL,
        password=security.hash_password(OLD_PASSWORD),
        first_name="Test",
        last_name="Household",
        email_verified_at=datetime.now(timezone.utc),
    ).model_dump(exclude={"session_version"})
    database.users.insert_one(user_doc)
    return TestClient(app, base_url="https://testserver"), users, mail, cooldowns


def test_signed_out_reset_replaces_password_and_retires_both_cookies(recovery):
    client, users, mail, _ = recovery
    previous = TestClient(app, base_url="https://testserver")
    assert previous.post("/auth/login", json={"email": EMAIL, "password": OLD_PASSWORD}).status_code == 200
    assert previous.get("/auth/me").status_code == 200

    assert client.post(REQUEST, json={"email": EMAIL.upper()}).status_code == 202
    mail.send_verification_email.assert_called_once_with(EMAIL, CODE, "password_reset")
    stored = users.collection.find_one({"email": EMAIL})
    assert stored["password_reset"]["code_hash"] != CODE

    settings = app.dependency_overrides[get_system_settings_service]()
    settings.clear_login_failures.reset_mock()
    response = client.post(CONFIRM, json=confirmation())
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    settings.clear_login_failures.assert_awaited_once_with(EMAIL)
    mail.send_password_reset_confirmation.assert_called_once_with(EMAIL)
    assert previous.get("/auth/me").status_code == 401
    assert previous.post("/auth/refresh").status_code == 401
    assert client.post("/auth/login", json={"email": EMAIL, "password": OLD_PASSWORD}).status_code == 401
    assert client.post("/auth/login", json={"email": EMAIL, "password": NEW_PASSWORD}).status_code == 200
    assert client.get("/auth/me").status_code == 200
    assert client.post("/auth/refresh").status_code == 200
    assert client.post(CONFIRM, json=confirmation()).status_code == 400


def test_requests_hide_account_state_and_limit_resends(recovery):
    client, users, mail, cooldowns = recovery
    for email, fields in (
        ("suspended@example.com", {"is_active": False}),
        ("unverified@example.com", {"email_verified_at": None}),
        ("google@example.com", {"password": None, "google_id": "google-account"}),
    ):
        account = users.collection.find_one({"email": EMAIL}, {"_id": 0})
        users.collection.insert_one({**account, "email": email, "id": email, **fields})
    known = client.post(REQUEST, json={"email": EMAIL})

    for email in (EMAIL, "unknown@example.com", "suspended@example.com", "unverified@example.com",
                  "google@example.com"):
        response = client.post(REQUEST, json={"email": email})
        assert response.status_code == known.status_code == 202
        assert response.json() == known.json()
    assert mail.send_verification_email.call_count == 1
    for _ in range(4):
        cooldowns.clear()
        assert client.post(REQUEST, json={"email": EMAIL}).json() == known.json()
    assert mail.send_verification_email.call_count == auth_service.PASSWORD_RESET_REQUEST_LIMIT


def test_bad_guesses_exhaust_code_and_a_new_code_replaces_it(recovery, monkeypatch):
    client, users, mail, cooldowns = recovery
    client.post(REQUEST, json={"email": EMAIL})
    for _ in range(auth_service.EMAIL_VERIFICATION_MAX_ATTEMPTS):
        assert client.post(CONFIRM, json=confirmation(code="000000")).status_code == 400
    assert client.post(CONFIRM, json=confirmation()).status_code == 400

    cooldowns.clear()
    monkeypatch.setattr(auth_service.secrets, "randbelow", lambda limit: 54321)
    client.post(REQUEST, json={"email": EMAIL})
    assert client.post(CONFIRM, json=confirmation()).status_code == 400
    assert client.post(CONFIRM, json=confirmation(code="054321")).status_code == 200


def test_expired_code_and_password_validation_are_safe(recovery):
    client, users, mail, _ = recovery
    client.post(REQUEST, json={"email": EMAIL})
    weak_password = "SensitiveTestPassword"
    long_password = "A1!" + "é" * 35 + "z"
    for values in (
        confirmation(new_password=weak_password, confirm_password=weak_password),
        confirmation(confirm_password="DoesNotMatch1!"),
        confirmation(new_password=long_password, confirm_password=long_password),
        confirmation(code="secret-invalid-code"),
    ):
        response = client.post(CONFIRM, json=values)
        assert response.status_code == 422
        assert all("input" not in issue for issue in response.json()["detail"])
        for field in ("code", "new_password", "confirm_password"):
            assert values[field] not in response.text

    users.collection.update_one(
        {"email": EMAIL},
        {"$set": {"password_reset.expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )
    assert client.post(CONFIRM, json=confirmation()).status_code == 400
    mail.send_password_reset_confirmation.assert_not_called()


def test_reset_code_is_atomic_under_two_submissions(recovery, monkeypatch):
    client, users, mail, _ = recovery
    client.post(REQUEST, json={"email": EMAIL})
    both_checked = Barrier(2)
    original_check = users.check_password_reset

    def check_together(*args):
        accepted = original_check(*args)
        both_checked.wait(timeout=5)
        return accepted

    monkeypatch.setattr(users, "check_password_reset", check_together)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(TestClient(app).post, CONFIRM, json=confirmation())
            for _ in range(2)
        ]
    assert sorted(result.result().status_code for result in futures) == [200, 400]
    assert users.get_by_email(EMAIL).session_version == 1
    mail.send_password_reset_confirmation.assert_called_once_with(EMAIL)


@pytest.mark.parametrize("edit", ["password", "email", "admin_email"])
def test_credential_changes_invalidate_pending_codes(recovery, edit):
    client, users, mail, _ = recovery
    client.post(REQUEST, json={"email": EMAIL})
    if edit == "password":
        users.update_password("recovery-user", security.hash_password("OtherPassword1!"))
    elif edit == "email":
        users.update_email("recovery-user", "new-address@example.com")
    else:
        users.update_fields("recovery-user", {"email": "new-address@example.com"})
        assert users.get_by_id("recovery-user").email_verified_at is None
    assert client.post(CONFIRM, json=confirmation()).status_code == 400
    assert client.post(CONFIRM, json=confirmation(email="new-address@example.com")).status_code == 400
    mail.send_password_reset_confirmation.assert_not_called()


def test_mail_contains_the_code_only_in_the_requested_reset_message(monkeypatch):
    smtp = Mock()
    monkeypatch.setattr("app.services.email_service.smtplib.SMTP", Mock(
        return_value=Mock(
            __enter__=Mock(return_value=smtp),
            __exit__=Mock(return_value=False),
        )
    ))
    mail_service = EmailService()
    # The application's older registration tests install a global mock of this method.
    mail_service._send_account_email(EMAIL, *get_password_reset_template(CODE, 5))
    mail_service.send_password_reset_confirmation(EMAIL)
    reset, notice = [message_from_string(call.args[2]) for call in smtp.sendmail.call_args_list]
    assert reset["To"] == notice["To"] == EMAIL
    assert reset["Subject"] == "Reset your password - WattTipid"
    assert notice["Subject"] == "Your password was reset - WattTipid"
    text_parts = [message.get_payload(0).get_payload(decode=True).decode() for message in (reset, notice)]
    assert CODE in text_parts[0]
    assert CODE not in text_parts[1]
