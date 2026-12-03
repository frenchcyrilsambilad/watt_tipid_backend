"""Checkout lifecycle and fulfillment using verified PayMongo events."""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core import config
from app.database.models import UserRole
from app.repositories.checkout import CheckoutRepository
from app.schemas.auth import User
from app.schemas.checkout import CheckoutRequest, CheckoutResponse
from app.schemas.subscription import PaymentMode, approved_plan
from app.services.paymongo import (
    InvalidWebhook, PayMongoError, PayMongoGateway, return_origin, verified_payment,
)
from app.services.payment_simulator import (
    SIMULATOR_CARDS, SimulatedPayMongoGateway, simulated_payment_event, simulator_enabled, simulator_secret,
)
from app.services.subscription_service import active_current, payment_mode, utc


class CheckoutService:
    def __init__(self, repo: CheckoutRepository, gateway: PayMongoGateway | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.repo = repo
        if gateway is None:
            gateway = SimulatedPayMongoGateway(repo.orders) if simulator_enabled() else PayMongoGateway()
        self.gateway = gateway
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def mode() -> PaymentMode:
        mode = payment_mode()
        if mode == "test" and simulator_enabled():
            return mode
        if mode is None or not config.PAYMONGO_WEBHOOK_SECRET or not config.PAYMONGO_SECRET_KEY.startswith(f"sk_{mode}_"):
            raise HTTPException(503, "PayMongo checkout is unavailable")
        return mode

    @staticmethod
    def household(actor: User) -> None:
        if actor.role != UserRole.USER or not actor.is_active:
            raise HTTPException(403, "An active household account is required")

    @staticmethod
    def response(order: dict[str, Any], failed_attempt: bool = False) -> CheckoutResponse:
        status = order["status"]
        if status in ("creating", "pending"):
            status = "failed" if failed_attempt else "pending"
        return CheckoutResponse(
            id=order["_id"], plan=order["plan"], mode=order["mode"], status=status,
            amount_centavos=order["amount_centavos"], checkout_url=order.get("checkout_url"),
            paid_at=order.get("paid_at"), period_end=order.get("period_end"),
        )

    def create(self, actor: User, data: CheckoutRequest) -> CheckoutResponse:
        self.household(actor)
        mode = self.mode()
        plan = approved_plan(data.plan_code)
        if not plan or plan.version != data.expected_plan_version:
            raise HTTPException(409, "The plan changed. Review its current price before continuing")
        try:
            origin = return_origin()
        except (PayMongoError, ValueError):
            raise HTTPException(503, "Checkout return address is unavailable") from None
        # PayMongo can generate payable QR Ph codes even with a test key.
        methods = (["card", "gcash", "paymaya"] if simulator_enabled() else ["card"]) if mode == "test" \
            else config.PAYMONGO_PAYMENT_METHODS
        if not methods:
            raise HTTPException(503, "No PayMongo payment method is configured")
        order_id = "WT-" + uuid5(NAMESPACE_URL, f"watttipid:{mode}:{actor.id}:{data.request_id}").hex
        order = self.repo.get(order_id)
        now = utc(self.clock())
        if not order:
            receipt_url = f"{origin}/plans?checkout={order_id}"
            try:
                order = self.repo.reserve({
                    "_id": order_id, "user_id": actor.id, "mode": mode, "status": "creating", "open": True,
                    "subscriber_name": f"{actor.first_name} {actor.last_name}".strip(),
                    "amount_centavos": plan.monthly_price_centavos, "plan": plan.model_dump(), "created_at": now,
                    "checkout_attributes": {
                        "line_items": [{"name": f"WattTipid {plan.name} (1 month)", "amount": plan.monthly_price_centavos,
                                        "currency": "PHP", "quantity": 1}],
                        "payment_method_types": methods, "success_url": receipt_url,
                        "cancel_url": f"{receipt_url}&returned=cancel",
                        "reference_number": order_id, "show_line_items": True, "pass_on_fees": False,
                    },
                })
            except DuplicateKeyError:
                raise HTTPException(409, "A checkout is changing. Try again") from None
        if order["plan"]["code"] != plan.code or order["plan"]["version"] != plan.version:
            raise HTTPException(409, "Resume or cancel your existing checkout before choosing another plan")
        if order["status"] != "creating":
            return self.response(order)
        order_id = order["_id"]
        account = self.repo.subscriptions.get_account_state(actor.id)
        active = active_current({"current": (account.get("paid") or {}).get(mode)}, now)
        if active and active["plan"]["code"] == "premium" and plan.code == "standard":
            self.repo.close(order_id, "creating", "failed")
            raise HTTPException(409, "Standard can be purchased after your Premium access ends")
        if now - utc(order["created_at"]) >= timedelta(hours=23):
            # No hosted URL was ever released. Never reuse a key after PayMongo's idempotency window.
            self.repo.close(order_id, "creating", "failed")
            return self.response(self.repo.get(order_id) or order)
        try:
            session = self.gateway.create(mode, order_id, order["checkout_attributes"])
            url = self.gateway.checkout_url(session["attributes"]["checkout_url"], session["id"])
            self.repo.bind_session(order_id, session["id"], url)
        except PayMongoError as exc:
            if exc.status in (400, 422):
                self.repo.close(order_id, "creating", "failed")
            else:
                raise HTTPException(503, "Checkout is temporarily unavailable. Retry the same request") from None
        except (KeyError, TypeError, ValueError):
            raise HTTPException(502, "PayMongo returned an invalid checkout session") from None
        return self.response(self.repo.get(order_id) or order)

    def owned_order(self, actor: User, order_id: str, mode: PaymentMode) -> dict[str, Any]:
        self.household(actor)
        order = self.repo.get(order_id)
        if not order or order["user_id"] != actor.id or order["mode"] != mode:
            raise HTTPException(404, "Checkout not found")
        return order

    def open_checkout(self, actor: User) -> CheckoutResponse | None:
        self.household(actor)
        mode = self.mode()
        order = self.repo.open_checkout(actor.id, mode)
        return self.response(order) if order else None

    def _read_provider(self, mode: PaymentMode, order: dict[str, Any], *, expire: bool = False) -> dict[str, Any]:
        session_id = order["provider_checkout_id"]
        action = self.gateway.expire if expire else self.gateway.retrieve
        session = action(mode, session_id)
        if session["id"] != session_id:
            raise PayMongoError()
        return session["attributes"]

    def get(self, actor: User, order_id: str) -> CheckoutResponse:
        mode = self.mode()
        order = self.owned_order(actor, order_id, mode)
        if order["status"] != "pending":
            return self.response(order)
        try:
            attrs = self._read_provider(mode, order)
        except PayMongoError:
            return self.response(self.repo.get(order_id) or order)
        if attrs.get("status") == "expired":
            self.repo.close(order_id, "pending", "cancelled")
        statuses = {payment.get("attributes", {}).get("status") for payment in attrs.get("payments") or []}
        intent = (attrs.get("payment_intent") or {}).get("attributes") or {}
        failed = bool(("failed" in statuses or intent.get("last_payment_error"))
                      and not statuses.intersection({"paid", "pending", "processing"}))
        return self.response(self.repo.get(order_id) or order, failed_attempt=failed)

    def cancel(self, actor: User, order_id: str) -> CheckoutResponse:
        mode = self.mode()
        order = self.owned_order(actor, order_id, mode)
        if order["status"] == "creating":
            if utc(self.clock()) - utc(order["created_at"]) < timedelta(hours=23):
                raise HTTPException(409, "Resume your checkout before cancelling")
            self.repo.close(order_id, "creating", "failed")
        if order["status"] == "pending":
            try:
                try:
                    attrs = self._read_provider(mode, order, expire=True)
                except PayMongoError as exc:
                    if exc.status != 400:
                        raise
                    attrs = self._read_provider(mode, order)
            except PayMongoError:
                raise HTTPException(503, "PayMongo could not confirm cancellation. Try again") from None
            if attrs.get("status") == "expired":
                self.repo.close(order_id, "pending", "cancelled")
        return self.response(self.repo.get(order_id) or order)

    def webhook(self, raw: bytes, signature: str) -> None:
        mode = self.mode()
        now = utc(self.clock())
        try:
            secret = simulator_secret() if simulator_enabled() else config.PAYMONGO_WEBHOOK_SECRET
            payment = verified_payment(raw, signature, secret, mode, now)
        except InvalidWebhook as exc:
            raise HTTPException(400, str(exc)) from None
        if payment is None:
            return
        order = self.repo.get(payment.order_id)
        if not order or order["mode"] != mode:
            return
        if payment.amount != order["amount_centavos"] or payment.paid_at < utc(order["created_at"]) - timedelta(minutes=5):
            raise HTTPException(400, "PayMongo payment does not match the checkout")
        try:
            self.repo.confirm(order, payment.checkout_id, payment.payment_id, payment.event_id, payment.paid_at, now)
        except (DuplicateKeyError, ValueError):
            raise HTTPException(409, "PayMongo payment conflicts with an existing checkout") from None

    def simulate_payment(
        self, actor: User, order_id: str, card_number: str | None = None,
        method: str = "card", outcome: str | None = None,
    ) -> CheckoutResponse:
        """Pay on the simulated hosted checkout page, then deliver the signed PayMongo-format webhook.

        Cards follow the listed test cards. GCash and Maya are authorized or failed on the page,
        as PayMongo's own test mode does for e-wallets.
        """
        if not simulator_enabled():
            raise HTTPException(404, "The test payment simulator is off")
        mode = self.mode()
        order = self.owned_order(actor, order_id, mode)
        if order["status"] != "pending":
            return self.response(order)
        if method == "card":
            outcome = SIMULATOR_CARDS.get(re.sub(r"[\s-]", "", card_number or ""))
            if outcome is None:
                raise HTTPException(422, "Use one of the listed test cards")
        elif method in ("gcash", "paymaya"):
            if outcome not in ("paid", "failed"):
                raise HTTPException(422, "Choose to authorize or fail the test payment")
            outcome = "paid" if outcome == "paid" else "wallet_declined"
        else:
            raise HTTPException(422, "Choose card, GCash or Maya")
        result = "paid" if outcome == "paid" else "failed"
        self.repo.orders.update_one(
            {"_id": order_id, "status": "pending", "simulated_expired": {"$ne": True}},
            {"$set": {"simulated_payment": result, "simulated_result": outcome, "payment_method": method}},
        )
        if result == "paid":
            now = utc(self.clock())
            raw, signature = simulated_payment_event(self.repo.get(order_id) or order, now, now)
            self.webhook(raw, signature)
        return self.get(actor, order_id)

    def resend_simulated_webhook(self, order_id: str) -> None:
        """Redeliver a paid order's webhook to show that a retry adds no revenue or access."""
        if not simulator_enabled():
            raise HTTPException(404, "The test payment simulator is off")
        order = self.repo.get(order_id)
        if not order or order["status"] != "succeeded" or order["mode"] != "test":
            raise HTTPException(404, "Paid test checkout not found")
        raw, signature = simulated_payment_event(order, order["paid_at"], utc(self.clock()))
        self.webhook(raw, signature)
