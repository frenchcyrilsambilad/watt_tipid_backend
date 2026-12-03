"""PayMongo checkout simulator: PayMongo-format sessions and signed events, test mode only."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import mongomock
import pytest
from fastapi import HTTPException

from app.core import config
from app.schemas.auth import User
from app.schemas.checkout import CheckoutRequest
from app.services import payment_simulator
from app.services.checkout_service import CheckoutService
from app.services.payment_simulator import SimulatedPayMongoGateway, simulated_payment_event, simulator_secret
from app.services.paymongo import InvalidWebhook, PayMongoError, verified_payment

NOW = datetime.now(timezone.utc).replace(microsecond=0)
ORIGIN = "https://preview.example.com"


@pytest.fixture
def simulator(monkeypatch):
    monkeypatch.setattr(config, "PAYMONGO_MODE", "test")
    monkeypatch.setattr(config, "PAYMONGO_SIMULATOR", True)
    monkeypatch.setattr(config, "PAYMONGO_SECRET_KEY", "")
    monkeypatch.setattr(config, "PAYMONGO_WEBHOOK_SECRET", "")
    monkeypatch.setattr(config, "PAYMONGO_RETURN_ORIGIN", ORIGIN)
    monkeypatch.setattr(config, "JWT_SECRET", "disposable-jwt-secret")


class FakeSubscriptions:
    def __init__(self):
        self.states = {}

    def get_account_state(self, user_id):
        return {"version": 0, "paid": self.states.get(user_id, {})}


class FakeRepo:
    """CheckoutRepository's order operations on mongomock; confirm records fulfilment once."""

    def __init__(self):
        self.orders = mongomock.MongoClient().db.orders
        self.subscriptions = FakeSubscriptions()
        self.confirmed = []

    def get(self, order_id):
        return self.orders.find_one({"_id": order_id})

    def open_checkout(self, user_id, mode):
        return self.orders.find_one({"user_id": user_id, "mode": mode, "open": True})

    def reserve(self, order):
        self.orders.insert_one(order.copy())
        return order

    def bind_session(self, order_id, provider_id, url):
        self.orders.update_one({"_id": order_id, "status": "creating"},
                               {"$set": {"provider_checkout_id": provider_id, "checkout_url": url, "status": "pending"}})

    def close(self, order_id, expected_status, status):
        self.orders.update_one({"_id": order_id, "status": expected_status},
                               {"$set": {"status": status, "open": False}, "$unset": {"checkout_url": ""}})

    def confirm(self, order, checkout_id, payment_id, event_id, paid_at, confirmed_at):
        saved = self.get(order["_id"])
        if saved["status"] == "succeeded":
            assert (saved["provider_payment_id"], saved["provider_checkout_id"]) == (payment_id, checkout_id)
            return
        assert saved["provider_checkout_id"] == checkout_id
        self.confirmed.append((order["_id"], payment_id, event_id))
        self.orders.update_one({"_id": order["_id"]}, {"$set": {
            "status": "succeeded", "open": False, "provider_payment_id": payment_id, "paid_at": paid_at,
        }})


def household(user_id="household"):
    return User(id=user_id, email=f"{user_id}@example.com", first_name="Demo", last_name="Household",
                is_active=True, barangay_city="Cebu", created_at=NOW)


def start(service, actor, plan="premium"):
    return service.create(actor, CheckoutRequest(plan_code=plan, expected_plan_version=2, request_id=uuid4()))


def test_simulator_is_test_mode_only(simulator, monkeypatch):
    assert payment_simulator.simulator_enabled()
    monkeypatch.setattr(config, "PAYMONGO_MODE", "live")
    assert not payment_simulator.simulator_enabled()
    gateway = SimulatedPayMongoGateway(mongomock.MongoClient().db.orders)
    with pytest.raises(PayMongoError):
        gateway.create("live", "WT-" + "a" * 32, {})


def test_simulated_event_passes_paymongo_signature_checks(simulator):
    order = {"_id": "WT-" + uuid4().hex, "provider_checkout_id": "cs_simexample", "amount_centavos": 19900}
    raw, signature = simulated_payment_event(order, NOW, NOW)
    paid = verified_payment(raw, signature, simulator_secret(), "test", NOW)
    assert paid and (paid.order_id, paid.checkout_id, paid.amount, paid.paid_at) == (
        order["_id"], "cs_simexample", 19900, NOW)
    assert paid.payment_id.startswith("pay_sim") and paid.event_id.startswith("evt_sim")
    with pytest.raises(InvalidWebhook):  # Never accepted as a live payment
        verified_payment(raw, signature, simulator_secret(), "live", NOW)
    with pytest.raises(InvalidWebhook):  # Signed with this deployment's secret only
        verified_payment(raw, signature, "another-secret", "test", NOW)
    with pytest.raises(InvalidWebhook):  # Stale deliveries are rejected
        verified_payment(raw, signature, simulator_secret(), "test", NOW + timedelta(minutes=6))


def test_checkout_fails_then_pays_once_and_ignores_redelivery(simulator):
    repo = FakeRepo()
    service = CheckoutService(repo, clock=lambda: NOW)
    actor = household()
    pending = start(service, actor)
    assert pending.status == "pending" and pending.amount_centavos == 19900 and pending.mode == "test"
    assert pending.checkout_url == f"{ORIGIN}/plans/test-checkout?checkout={pending.id}"

    with pytest.raises(HTTPException) as unknown:
        service.simulate_payment(actor, pending.id, "4111 1111 1111 1111")
    assert unknown.value.status_code == 422
    with pytest.raises(HTTPException) as other:
        service.simulate_payment(household("other"), pending.id, "4343 4343 4343 4345")
    assert other.value.status_code == 404

    declined = service.simulate_payment(actor, pending.id, "4400 0000 0000 0016")
    assert declined.status == "failed" and not repo.confirmed

    paid = service.simulate_payment(actor, pending.id, "4343-4343-4343-4345")
    assert paid.status == "succeeded" and len(repo.confirmed) == 1
    assert service.simulate_payment(actor, pending.id, "4343434343434345").status == "succeeded"
    service.resend_simulated_webhook(pending.id)
    assert len(repo.confirmed) == 1  # A retry adds no revenue or access


def test_cancel_expires_unpaid_simulated_checkout(simulator):
    repo = FakeRepo()
    service = CheckoutService(repo, clock=lambda: NOW)
    actor = household()
    pending = start(service, actor)
    assert service.cancel(actor, pending.id).status == "cancelled"
    assert service.simulate_payment(actor, pending.id, "4343434343434345").status == "cancelled"
    assert not repo.confirmed


def test_simulator_is_unavailable_when_switched_off(simulator, monkeypatch):
    monkeypatch.setattr(config, "PAYMONGO_SIMULATOR", False)
    service = CheckoutService(FakeRepo(), clock=lambda: NOW)
    with pytest.raises(HTTPException) as off:
        service.simulate_payment(household(), "WT-" + "a" * 32, "4343434343434345")
    assert off.value.status_code == 404


def test_ewallets_are_authorized_or_failed_and_recorded(simulator):
    repo = FakeRepo()
    service = CheckoutService(repo, clock=lambda: NOW)
    actor = household()
    pending = start(service, actor)
    with pytest.raises(HTTPException) as unknown:
        service.simulate_payment(actor, pending.id, method="grab_pay", outcome="paid")
    assert unknown.value.status_code == 422
    failed = service.simulate_payment(actor, pending.id, method="paymaya", outcome="failed")
    assert failed.status == "failed" and not repo.confirmed
    paid = service.simulate_payment(actor, pending.id, method="gcash", outcome="paid")
    assert paid.status == "succeeded" and len(repo.confirmed) == 1
    assert repo.get(pending.id)["payment_method"] == "gcash"


def test_simulated_payment_request_needs_the_right_inputs():
    from pydantic import ValidationError
    from app.schemas.checkout import SimulatedPaymentRequest
    assert SimulatedPaymentRequest(card_number="4343 4343 4343 4345").method == "card"
    assert SimulatedPaymentRequest(method="gcash", outcome="paid").outcome == "paid"
    with pytest.raises(ValidationError):
        SimulatedPaymentRequest(method="gcash")
    with pytest.raises(ValidationError):
        SimulatedPaymentRequest(method="card")
