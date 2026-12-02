"""PayMongo Hosted Checkout and signed webhook parsing."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core import config
from app.schemas.subscription import PaymentMode


class PayMongoError(Exception):
    def __init__(self, status: int | None = None):
        self.status = status


class InvalidWebhook(ValueError):
    pass


@dataclass(frozen=True)
class VerifiedPayment:
    order_id: str
    checkout_id: str
    payment_id: str
    event_id: str | None
    amount: int
    currency: str
    paid_at: datetime


def provider_id(value: Any, prefix: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[A-Za-z0-9]{1,100}", value):
        raise ValueError("Invalid PayMongo ID")
    return value


def checkout_url(value: str, session_id: str) -> str:
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc != "checkout.paymongo.com" or url.path != f"/{session_id}":
        raise ValueError("Invalid PayMongo checkout URL")
    return value


def return_origin() -> str:
    origin = config.PAYMONGO_RETURN_ORIGIN.rstrip("/")
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment):
        raise PayMongoError()
    return origin


class PayMongoGateway:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    checkout_url = staticmethod(checkout_url)

    def _request(self, mode: PaymentMode, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        secret = config.PAYMONGO_SECRET_KEY
        if not secret.startswith(f"sk_{mode}_"):
            raise PayMongoError()
        try:
            if self.client is not None:
                response = self.client.request(method, "https://api.paymongo.com" + path, auth=(secret, ""), **kwargs)
            else:
                with httpx.Client(timeout=8) as client:
                    response = client.request(method, "https://api.paymongo.com" + path, auth=(secret, ""), **kwargs)
            response.raise_for_status()
            data = response.json()["data"]
            if data["type"] != "checkout_session" or not isinstance(data["attributes"], dict):
                raise ValueError
            provider_id(data["id"], "cs_")
            if "livemode" in data["attributes"] and data["attributes"]["livemode"] is not (mode == "live"):
                raise ValueError
            return data
        except httpx.HTTPStatusError as exc:
            raise PayMongoError(exc.response.status_code) from None
        except (httpx.RequestError, KeyError, TypeError, ValueError):
            raise PayMongoError() from None

    def create(self, mode: PaymentMode, order_id: str, attributes: dict[str, Any]) -> dict[str, Any]:
        return self._request(mode, "POST", "/v2/checkout_sessions",
                             headers={"Idempotency-Key": order_id}, json={"data": {"attributes": attributes}})

    def retrieve(self, mode: PaymentMode, session_id: str) -> dict[str, Any]:
        return self._request(mode, "GET", f"/v1/checkout_sessions/{session_id}")

    def expire(self, mode: PaymentMode, session_id: str) -> dict[str, Any]:
        return self._request(mode, "POST", f"/v1/checkout_sessions/{session_id}/expire")


def _event_time(value: Any) -> datetime:
    if type(value) is int:
        return datetime.fromtimestamp(value, timezone.utc)
    if isinstance(value, str):
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is not None:
            return result.astimezone(timezone.utc)
    raise ValueError("Invalid PayMongo timestamp")


def verified_payment(
    raw: bytes, signature: str, secret: str, mode: PaymentMode, now: datetime,
) -> VerifiedPayment | None:
    try:
        parts = dict(field.strip().split("=", 1) for field in signature.split(","))
        timestamp = parts["t"]
        if not re.fullmatch(r"[0-9]{1,12}", timestamp) or abs(now.timestamp() - int(timestamp)) > 300:
            raise ValueError
        digest = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        candidate = parts["li" if mode == "live" else "te"]
        if not re.fullmatch(r"[0-9a-f]{64}", candidate) or not hmac.compare_digest(candidate, digest):
            raise ValueError
        payload = json.loads(raw)
        data = payload["data"]
        if payload.get("event_type") == "send.webhook":
            event = data
            event_id = None
        else:
            if data["type"] != "event":
                raise ValueError
            event = data["attributes"]
            event_id = provider_id(data["id"], "evt_")
        if event["livemode"] is not (mode == "live"):
            raise ValueError
        if event["type"] != "checkout_session.payment.paid":
            return None
        session = event["data"]
        if session["type"] != "checkout_session":
            raise ValueError
        attrs = session["attributes"]
        reference = attrs.get("reference_number")
        # PayMongo can deliver paid checkouts created elsewhere on the same account.
        if not isinstance(reference, str) or not re.fullmatch(r"WT-[a-f0-9]{32}", reference):
            return None
        paid, = [item for item in attrs["payments"] if item["attributes"]["status"] == "paid"]
        payment = paid["attributes"]
        amount = payment["amount"]
        if type(amount) is not int or amount <= 0 or payment["currency"] != "PHP":
            raise ValueError
        paid_at = _event_time(payment.get("paid_at") or event["created_at"])
        if paid_at.timestamp() > now.timestamp() + 300:
            raise ValueError
        return VerifiedPayment(reference, provider_id(session["id"], "cs_"),
                               provider_id(paid["id"], "pay_"), event_id, amount, "PHP", paid_at)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        raise InvalidWebhook("Invalid PayMongo webhook") from None
