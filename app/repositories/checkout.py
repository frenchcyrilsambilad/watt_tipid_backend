"""Checkout orders and atomic fulfillment of verified PayMongo payments."""

from datetime import datetime
from typing import Any

from pymongo.client_session import ClientSession
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from app.repositories.subscription import SubscriptionRepository, restore_utc
from app.schemas.subscription import PaidPlanCode, PaymentMode
from app.services.subscription_service import next_billing_date


class CheckoutRepository:
    def __init__(self, orders: Collection, subscriptions: SubscriptionRepository):
        self.orders = orders
        self.subscriptions = subscriptions

    def get(self, order_id: str) -> dict[str, Any] | None:
        return restore_utc(self.orders.find_one({"_id": order_id}))

    def open_checkout(self, user_id: str, mode: PaymentMode) -> dict[str, Any] | None:
        return restore_utc(self.orders.find_one({"user_id": user_id, "mode": mode, "open": True}))

    def reserve(self, order: dict[str, Any]) -> dict[str, Any]:
        """One open checkout per household and mode, with permanent request-id replay."""
        try:
            self.orders.insert_one(order.copy())
            return order
        except DuplicateKeyError:
            existing = self.get(order["_id"])
            if existing:
                return existing
            active = self.open_checkout(order["user_id"], order["mode"])
            if active:
                return active
            # The competing request closed between the insert and the lookup.
            self.orders.insert_one(order.copy())
            return order

    def bind_session(self, order_id: str, provider_id: str, url: str) -> None:
        self.orders.update_one(
            {"_id": order_id, "status": "creating"},
            {"$set": {"provider_checkout_id": provider_id, "checkout_url": url, "status": "pending"}},
        )

    def close(self, order_id: str, expected_status: str, status: str) -> None:
        self.orders.update_one(
            {"_id": order_id, "status": expected_status},
            {"$set": {"status": status, "open": False}, "$unset": {"checkout_url": ""}},
        )

    def confirm(
        self, order: dict[str, Any], checkout_id: str, payment_id: str, event_id: str | None,
        paid_at: datetime, confirmed_at: datetime,
    ) -> None:
        user_id = order["user_id"]
        mode = order["mode"]
        accounts = self.subscriptions.accounts
        self.subscriptions.ensure_account(user_id)

        def fulfill(session: ClientSession) -> None:
            saved = restore_utc(self.orders.find_one({"_id": order["_id"]}, session=session))
            if saved is None:
                raise RuntimeError("Checkout disappeared during payment confirmation")
            if saved["status"] == "succeeded":
                if saved["provider_payment_id"] == payment_id and saved["provider_checkout_id"] == checkout_id:
                    return
                raise ValueError("Checkout has already been fulfilled")
            if saved["status"] != "pending":
                raise ValueError("Checkout is closed")
            if saved.get("provider_checkout_id") != checkout_id:
                raise ValueError("Mismatched checkout session")

            activated_at = max(paid_at, confirmed_at)
            account = restore_utc(accounts.find_one({"user_id": user_id}, session=session)) or {}
            previous = (account.get("paid") or {}).get(mode)
            if previous is not None and previous["period_end"] > activated_at:
                period_start = previous["period_end"]
                access_start = previous["period_start"]
            else:
                period_start = access_start = activated_at
            period_end = next_billing_date(period_start)
            self.orders.update_one(
                {"_id": order["_id"]},
                {"$set": {
                    "status": "succeeded", "open": False, "provider_checkout_id": checkout_id,
                    "provider_payment_id": payment_id, "provider_event_id": event_id,
                    "paid_at": paid_at, "confirmed_at": confirmed_at,
                    "period_start": period_start, "period_end": period_end,
                }, "$unset": {"checkout_url": ""}},
                session=session,
            )
            result = accounts.update_one(
                {"user_id": user_id},
                {"$set": {f"paid.{mode}": {
                    "subscription_id": order["_id"], "status": "active", "plan": order["plan"],
                    "period_start": access_start,
                    "period_end": period_end,
                }}, "$inc": {"version": 1}},
                session=session,
            )
            if result.matched_count != 1:
                raise RuntimeError("Subscription account disappeared during payment confirmation")

        with accounts.database.client.start_session() as session:
            session.with_transaction(fulfill)

    def confirmed_payments(
        self, mode: PaymentMode, after: datetime, before: datetime, plan: PaidPlanCode | None,
    ) -> list[dict[str, Any]]:
        query: dict[str, Any] = {
            "mode": mode, "status": "succeeded", "paid_at": {"$gte": after, "$lt": before}
        }
        if plan:
            query["plan.code"] = plan
        return restore_utc(list(self.orders.find(query).sort([("paid_at", 1), ("_id", 1)])))
