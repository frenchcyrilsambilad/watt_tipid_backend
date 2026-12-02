"""Provider contract tests; opt into a disposable replica set for full API verification."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import mongomock
import pytest
from fastapi.testclient import TestClient
from pymongo.synchronous.mongo_client import MongoClient

from app.core import config
from app.database.models import UserRole
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import (
    get_appliance_repository, get_subscription_repository, get_user_repository,
)
from app.main import app
from app.middleware import rate_limit
from app.repositories.appliance import ApplianceRepository
from app.repositories.checkout import CheckoutRepository
from app.repositories.subscription import SubscriptionRepository
from app.repositories.user import UserRepository
from app.routers.checkout import get_checkout_repository, get_checkout_service
from app.routers.subscriptions import get_subscription_service
from app.schemas.auth import User
from app.services.checkout_service import CheckoutService
from app.services.paymongo import InvalidWebhook, PayMongoGateway, verified_payment
from app.services.replacement_service import ReplacementService
from app.services.subscription_service import SubscriptionService


NOW = datetime.now(timezone.utc).replace(microsecond=0)
ORDER = "WT-" + uuid4().hex
SIGNING_SECRET = "disposable-paymongo-signing-secret"
SESSION = "cs_example"
PAYMENT = "pay_example"


def signed_event(order=ORDER, *, amount=19900, live=False, alternate=False,
                 session=SESSION, payment=PAYMENT, paid_at=NOW, sign_at=NOW):
    attrs = {
        "type": "checkout_session.payment.paid", "livemode": live,
        "created_at": paid_at.isoformat() if alternate else int(paid_at.timestamp()),
        "data": {
            "id": session, "type": "checkout_session",
            "attributes": {
                "reference_number": order, "payments": [
                    {"id": payment, "attributes": {"amount": amount, "currency": "PHP", "status": "paid"}}
                ],
            },
        },
    }
    event = {"event_type": "send.webhook", "data": attrs} if alternate else {
        "data": {"type": "event", "id": "evt_example", "attributes": attrs},
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    stamp = str(int(sign_at.timestamp()))
    digest = hmac.new(SIGNING_SECRET.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, f"t={stamp},te={digest if not live else ''},li={digest if live else ''}"


@pytest.mark.parametrize("alternate", [False, True])
def test_verified_webhook_rejects_tampering_wrong_mode_and_stale_signatures(alternate):
    raw, signature = signed_event(alternate=alternate)
    paid = verified_payment(raw, signature, SIGNING_SECRET, "test", NOW)
    assert paid and (paid.order_id, paid.payment_id, paid.amount, paid.paid_at) == (ORDER, PAYMENT, 19900, NOW)
    with pytest.raises(InvalidWebhook):
        verified_payment(raw + b" ", signature, SIGNING_SECRET, "test", NOW)
    with pytest.raises(InvalidWebhook):
        verified_payment(raw, signature, SIGNING_SECRET, "live", NOW)
    with pytest.raises(InvalidWebhook):
        verified_payment(raw, signature, SIGNING_SECRET, "test", NOW + timedelta(minutes=6))


@pytest.mark.parametrize("reference", [None, "OTHER-ORDER"])
def test_verified_webhook_ignores_paid_checkouts_outside_watttipid(reference):
    raw, signature = signed_event(reference)
    assert verified_payment(raw, signature, SIGNING_SECRET, "test", NOW) is None
    with pytest.raises(InvalidWebhook):
        verified_payment(raw + b" ", signature, SIGNING_SECRET, "test", NOW)


def test_matching_energy_labels_and_exact_sku_affiliate(monkeypatch):
    db = mongomock.MongoClient().watttipid
    users = UserRepository(db.users)
    db.users.insert_one({
        "id": "household", "email": "test@example.com", "first_name": "Demo", "last_name": "Household",
        "barangay_city": "Cebu", "created_at": NOW, "settings": {"electricity_rate_php_kwh": 12.5},
    })
    for appliance_id, name, category, hours in (
        ("ac", "Air conditioner", "Cooling", 6), ("fridge", "Fridge", "Kitchen", 24),
    ):
        db.appliances.insert_one({
            "id": appliance_id, "user_id": "household", "name": name, "category": category,
            "daily_usage_hours": hours, "wattage_watts": 900, "quantity": 2, "is_active": True,
            "created_at": NOW, "updated_at": NOW,
        })
    service = ReplacementService(ApplianceRepository(db.appliances), users)
    assert service.recommendations("household", "ac") == []
    assert service.recommendations("household", "ac", current_capacity="fridge_210l", current_monthly_kwh=120) == []
    monkeypatch.setattr(config, "AFFILIATE_URL_CS_U9CKQ", "https://example.com/product/cs-u9ckq")
    monkeypatch.setattr(config, "AFFILIATE_URL_HT220IVFBPH", "javascript:alert(1)")
    ac, = service.recommendations("household", "ac", current_capacity="ac_1hp",
                                  current_monthly_kwh=80, purchase_cost_php=20000)
    assert ac.current_monthly_kwh == 160 and ac.replacement_monthly_kwh == 100.8
    assert ac.monthly_savings_php == 740 and ac.simple_payback_months == 27
    assert ac.affiliate_url == "https://example.com/product/cs-u9ckq"
    fridge, = service.recommendations("household", "fridge", current_capacity="fridge_210l", current_monthly_kwh=40)
    assert fridge.replacement_monthly_kwh == 47.4 and fridge.monthly_savings_php == 407.5
    assert fridge.affiliate_url is None
    assert service.recommendations("household", "fridge", current_capacity="fridge_210l", current_monthly_kwh=20) == []


@pytest.fixture
def replica_db():
    url = os.getenv("WATTTIPID_CHECKOUT_TEST_MONGO")
    if not url:
        pytest.skip("Set WATTTIPID_CHECKOUT_TEST_MONGO to a disposable local replica set")
    if not url.startswith("mongodb://127.0.0.1:") or "replicaSet=" not in url:
        pytest.fail("The checkout integration test requires a local replica set")
    database_name = f"watttipid_checkout_test_{uuid4().hex}"
    with MongoClient(url, serverSelectionTimeoutMS=5000) as driver:
        db = driver[database_name]
        db.accounts.create_index("user_id", unique=True)
        db.orders.create_index([("mode", 1), ("user_id", 1)], unique=True, partialFilterExpression={"open": True})
        for field in ("provider_checkout_id", "provider_payment_id"):
            db.orders.create_index(field, unique=True, partialFilterExpression={field: {"$type": "string"}})
        try:
            yield db
        finally:
            driver.drop_database(database_name)


def test_checkout_api_and_reports_commit_once_on_replica_set(replica_db, monkeypatch):
    db = replica_db
    monkeypatch.setattr(config, "PAYMONGO_MODE", "test")
    monkeypatch.setattr(config, "PAYMONGO_SECRET_KEY", "sk_test_disposable")
    monkeypatch.setattr(config, "PAYMONGO_WEBHOOK_SECRET", SIGNING_SECRET)
    monkeypatch.setattr(config, "PAYMONGO_RETURN_ORIGIN", "https://preview.example.com")
    monkeypatch.setattr(config, "PAYMONGO_PAYMENT_METHODS", ["qrph"])
    redis = AsyncMock()
    redis.incr.return_value = 1
    monkeypatch.setattr(rate_limit, "redis_client", redis)
    users = UserRepository(db.users)
    subscriptions = SubscriptionRepository(db.plans, db.accounts)
    repo = CheckoutRepository(db.orders, subscriptions)
    demo_user = User(id="household", email="test@example.com", first_name="Demo", last_name="Household",
                     is_active=True, barangay_city="Cebu", created_at=NOW)
    actors = {"household": demo_user, "other": demo_user.model_copy(update={"id": "other"}),
              "admin": demo_user.model_copy(update={"id": "admin", "role": UserRole.ADMIN})}
    db.users.insert_many([user.model_dump() for user in actors.values()])
    active_actor = {"value": demo_user}

    async def get_actor():
        return active_actor["value"]

    created = []
    provider_status = {}

    def paymongo(request):
        if request.url.path == "/v2/checkout_sessions":
            payload = json.loads(request.content)["data"]["attributes"]
            assert request.headers["idempotency-key"] == payload["reference_number"]
            assert payload["payment_method_types"] == ["card"]
            assert f"/plans?checkout={payload['reference_number']}" in payload["success_url"]
            created.append(payload)
            session_id = f"cs_check{len(created)}"
            provider_status.update(id=session_id, payment="pending", status="active")
        else:
            session_id = provider_status["id"]
            if request.url.path.endswith("/expire"):
                if provider_status["payment"] in ("pending", "paid"):
                    return httpx.Response(400)
                provider_status["status"] = "expired"
        return httpx.Response(200, json={"data": {
            "id": session_id, "type": "checkout_session", "attributes": {
                "livemode": config.PAYMONGO_MODE == "live", "status": provider_status["status"],
                "payments": [{"attributes": {"status": provider_status["payment"]}}],
                "checkout_url": f"https://checkout.paymongo.com/{session_id}#secret",
            },
        }})

    with httpx.Client(transport=httpx.MockTransport(paymongo)) as provider_client, TestClient(app) as client:
        checkout = CheckoutService(repo, PayMongoGateway(provider_client), lambda: NOW)
        for dependency, implementation in {
            get_checkout_repository: lambda: repo, get_checkout_service: lambda: checkout,
            get_subscription_repository: lambda: subscriptions, get_user_repository: lambda: users,
            get_subscription_service: lambda: SubscriptionService(subscriptions, users, lambda: NOW),
            get_appliance_repository: lambda: ApplianceRepository(db.appliances),
            get_current_user: get_actor,
        }.items():
            monkeypatch.setitem(app.dependency_overrides, dependency, implementation)

        checkout_path = "/subscriptions/checkout"
        report_path = "/admin/reports/subscribers"
        request = {"request_id": str(uuid4()), "expected_plan_version": 2, "plan_code": "premium"}
        assert client.get(report_path).status_code == 403
        assert client.get(checkout_path).json() is None
        start = client.post(checkout_path, json=request)
        assert start.status_code == 200, start.text
        purchase = start.json()
        assert purchase["status"] == "pending" and purchase["amount_centavos"] == 19900
        assert client.post(checkout_path, json=request).json() == purchase
        assert len(created) == 1 and created[0]["line_items"][0]["amount"] == 19900
        reference = purchase["id"]
        payment_path = f"{checkout_path}/{reference}"

        active_actor["value"] = actors["other"]
        assert client.get(payment_path).status_code == 404
        active_actor["value"] = demo_user
        assert client.post(payment_path + "/cancel").json()["status"] == "pending"
        provider_status["payment"] = "failed"
        assert client.get(payment_path).json()["status"] == "failed"
        provider_status["payment"] = "paid"
        assert client.get(payment_path).json()["status"] == "pending"
        assert client.get("/subscriptions/me").json()["current_plan"]["code"] == "free"
        recommendation = "/energy/appliances/unknown/replacement-recommendations"
        assert client.get(recommendation).status_code == 403

        def webhook(**values):
            raw, signature = signed_event(reference, **values)
            return client.post("/webhooks/paymongo", content=raw, headers={"Paymongo-Signature": signature}).status_code

        raw, signature = signed_event("OTHER-ORDER", session="cs_check1")
        acknowledgment = client.post("/webhooks/paymongo", content=raw, headers={"Paymongo-Signature": signature})
        assert acknowledgment.status_code == 200 and acknowledgment.json() == {"received": True}
        assert client.get("/subscriptions/me").json()["current_plan"]["code"] == "free"

        assert webhook(amount=9900, session="cs_check1") == 400
        assert webhook(session="cs_wrong") == 409
        with ThreadPoolExecutor(max_workers=4) as pool:
            calls = [pool.submit(webhook, session="cs_check1") for _ in range(4)]
        assert [call.result() for call in calls] == [200] * 4
        assert client.get(payment_path).json()["status"] == "succeeded"
        current = client.get("/subscriptions/me").json()
        assert current["version"] == 1 and current["current_plan"]["code"] == "premium"
        assert current["period_end"] == client.get(payment_path).json()["period_end"]
        assert client.get(recommendation).status_code == 404  # Premium gate passed.
        assert client.get(checkout_path).json() is None

        paid_order = repo.get(reference)
        another = client.post(checkout_path, json={**request, "request_id": str(uuid4())}).json()
        raw, signature = signed_event(another["id"], session="cs_check2")
        duplicate = client.post("/webhooks/paymongo", content=raw, headers={"Paymongo-Signature": signature})
        assert duplicate.status_code == 409
        assert repo.get(another["id"])["status"] == "pending"
        assert client.get("/subscriptions/me").json()["version"] == 1
        provider_status["payment"] = "failed"
        assert client.post(f"{checkout_path}/{another['id']}/cancel").json()["status"] == "cancelled"
        assert client.post(checkout_path, json={**request, "request_id": str(uuid4()), "plan_code": "standard"}).status_code == 409

        active_actor["value"] = actors["admin"]
        ph_day = (paid_order["paid_at"] + timedelta(hours=8)).date().isoformat()
        dates = f"from_date={ph_day}&to_date={ph_day}"
        test_report = client.get(f"{report_path}?mode=test&{dates}").json()
        assert test_report["counts_by_plan"] == {"standard": 0, "premium": 1}
        assert test_report["subscriber_count"] == 1 and test_report["test_volume_centavos"] == 19900
        assert test_report["revenue_centavos"] == 0
        row, = test_report["rows"]
        assert (row["subscriber_name"], row["amount_paid_centavos"], row["months_paid"], row["status"]) == (
            "Demo Household", 19900, 1, "active",
        )
        assert row["payments"][0]["provider_payment_id"] == PAYMENT
        assert row["access_ends_at"] == current["period_end"]
        assert 28 <= row["days_remaining"] <= 31
        assert client.get(f"{report_path}?mode=test&plan=standard&{dates}").json()["subscriber_count"] == 0
        live_report = client.get(f"{report_path}?mode=live&{dates}").json()
        assert live_report["revenue_centavos"] == live_report["subscriber_count"] == 0
        assert client.get(f"{report_path}?from_date=2025-08-01&to_date=2025-07-31").status_code == 400
        active_actor["value"] = demo_user
        monkeypatch.setattr(config, "PAYMONGO_MODE", "live")
        assert client.get("/subscriptions/me").json()["current_plan"]["code"] == "free"
        assert client.post(checkout_path, json=request).status_code == 503  # Test key cannot be used in live mode.
        # A mocked live-mode provider still uses local fixtures and sends no payment request.
        monkeypatch.setattr(config, "PAYMONGO_SECRET_KEY", "sk_live_disposable")
        monkeypatch.setattr(config, "PAYMONGO_PAYMENT_METHODS", ["card"])
        standard = client.post(checkout_path, json={**request, "plan_code": "standard"}).json()
        assert standard["mode"] == "live" and standard["amount_centavos"] == 9900
        raw, signature = signed_event(standard["id"], amount=9900, live=True,
                                     session="cs_check3", payment="pay_liveexample")
        acknowledgment = client.post("/webhooks/paymongo", content=raw, headers={"Paymongo-Signature": signature})
        assert acknowledgment.status_code == 200
        assert acknowledgment.json() == {"received": True}
        state = client.get("/subscriptions/me").json()
        assert state["current_plan"]["code"] == "standard" and state["current_plan"]["appliance_limit"] == 25
        assert client.get(recommendation).status_code == 403
        active_actor["value"] = actors["admin"]
        live_report = client.get(f"{report_path}?mode=live&{dates}").json()
        assert live_report["revenue_centavos"] == 9900 and live_report["test_volume_centavos"] == 0
        assert live_report["counts_by_plan"] == {"standard": 1, "premium": 0}
        repeated_test_report = client.get(f"{report_path}?mode=test&{dates}").json()
        assert repeated_test_report["rows"] == test_report["rows"]
        assert repeated_test_report["test_volume_centavos"] == 19900 and repeated_test_report["revenue_centavos"] == 0
