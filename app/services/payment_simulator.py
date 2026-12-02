"""Test-only stand-in for PayMongo Hosted Checkout.

WattTipid's PayMongo merchant account is still on PayMongo's waitlist, so no test API
keys exist yet. With ``PAYMONGO_MODE=test`` and ``PAYMONGO_SIMULATOR=true`` the backend
uses this gateway instead of api.paymongo.com. Checkout sessions and payment events use
PayMongo's formats and are signed the way PayMongo signs webhooks, so checkout state,
signature verification, idempotent fulfilment and the subscriber report run the same code
as with real PayMongo test keys. Every simulated payment is recorded in test mode and is
never counted as revenue. Live mode can never use the simulator.
"""

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from pymongo.collection import Collection

from app.core import config
from app.schemas.subscription import PaymentMode
from app.services.paymongo import PayMongoError, return_origin

SIMULATOR_PATH = "/plans/test-checkout"

# Card numbers accepted by the simulated checkout page and the result each produces.
SIMULATOR_CARDS: dict[str, str] = {
    "4343434343434345": "paid",
    "5555444444444457": "paid",
    "4400000000000016": "card_declined",
    "5100000000000198": "insufficient_funds",
}


def simulator_enabled() -> bool:
    return config.PAYMONGO_SIMULATOR and config.PAYMONGO_MODE == "test" and bool(config.JWT_SECRET)


def simulator_secret() -> str:
    """Webhook signing secret derived from the deployment's own JWT secret."""
    return hmac.new(config.JWT_SECRET.encode(), b"watttipid-paymongo-simulator", hashlib.sha256).hexdigest()


def _suffix(order_id: str) -> str:
    return order_id.removeprefix("WT-")


def simulated_payment_event(order: dict[str, Any], paid_at: datetime, signed_at: datetime) -> tuple[bytes, str]:
    """A signed ``checkout_session.payment.paid`` event for an order, in PayMongo's format.

    IDs derive from the order, so a repeated delivery is the same payment and event.
    """
    suffix = _suffix(order["_id"])
    if paid_at.tzinfo is None:  # MongoDB returns naive UTC datetimes
        paid_at = paid_at.replace(tzinfo=timezone.utc)
    attrs = {
        "type": "checkout_session.payment.paid", "livemode": False, "created_at": int(paid_at.timestamp()),
        "data": {
            "id": order["provider_checkout_id"], "type": "checkout_session",
            "attributes": {
                "reference_number": order["_id"],
                "payments": [{"id": f"pay_sim{suffix}", "attributes": {
                    "amount": order["amount_centavos"], "currency": "PHP", "status": "paid",
                    "paid_at": int(paid_at.timestamp()),
                }}],
            },
        },
    }
    raw = json.dumps({"data": {"type": "event", "id": f"evt_sim{suffix}", "attributes": attrs}},
                     separators=(",", ":")).encode()
    stamp = str(int(signed_at.timestamp()))
    digest = hmac.new(simulator_secret().encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, f"t={stamp},te={digest},li="


class SimulatedPayMongoGateway:
    """Same interface as PayMongoGateway, backed by the checkout order documents."""

    def __init__(self, orders: Collection):
        self.orders = orders

    @staticmethod
    def checkout_url(value: str, session_id: str) -> str:
        url = urlsplit(value)
        origin = urlsplit(return_origin())
        if (url.scheme, url.netloc, url.path) != (origin.scheme, origin.netloc, SIMULATOR_PATH) \
                or not re.fullmatch(r"checkout=WT-[a-f0-9]{32}", url.query) or not session_id.startswith("cs_sim"):
            raise ValueError("Invalid simulated checkout URL")
        return value

    @staticmethod
    def _require_test(mode: PaymentMode) -> None:
        if mode != "test" or not simulator_enabled():
            raise PayMongoError()

    def create(self, mode: PaymentMode, order_id: str, attributes: dict[str, Any]) -> dict[str, Any]:
        self._require_test(mode)
        session_id = f"cs_sim{_suffix(order_id)}"
        url = f"{return_origin()}{SIMULATOR_PATH}?checkout={order_id}"
        return {"id": session_id, "type": "checkout_session",
                "attributes": {"checkout_url": url, "status": "active", "livemode": False, "payments": []}}

    def _session(self, session_id: str) -> dict[str, Any]:
        order = self.orders.find_one({"provider_checkout_id": session_id})
        if not order:
            raise PayMongoError(404)
        payment = order.get("simulated_payment")
        return {"id": session_id, "type": "checkout_session", "attributes": {
            "status": "expired" if order.get("simulated_expired") else "active", "livemode": False,
            "payments": [{"attributes": {"status": payment}}] if payment else [],
        }}

    def retrieve(self, mode: PaymentMode, session_id: str) -> dict[str, Any]:
        self._require_test(mode)
        return self._session(session_id)

    def expire(self, mode: PaymentMode, session_id: str) -> dict[str, Any]:
        self._require_test(mode)
        # Like PayMongo, a session with a payment in progress or completed cannot be expired.
        result = self.orders.update_one(
            {"provider_checkout_id": session_id, "simulated_payment": {"$nin": ["paid", "processing"]}},
            {"$set": {"simulated_expired": True}},
        )
        if result.matched_count != 1:
            raise PayMongoError(400)
        return self._session(session_id)
