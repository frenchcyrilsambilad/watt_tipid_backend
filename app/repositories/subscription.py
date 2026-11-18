"""Store subscription account state and serialize entitlement changes."""

from typing import Any, Callable, TypeVar
from datetime import datetime, timezone
from pymongo import ReturnDocument
from pymongo.client_session import ClientSession
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError
from app.schemas.subscription import PaymentMode

T = TypeVar("T")


def restore_utc(value: Any) -> Any:
    """Mongo's default codec returns naive UTC, including nested receipt timestamps."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, dict):
        return {key: restore_utc(item) for key, item in value.items()}
    if isinstance(value, list):
        return [restore_utc(item) for item in value]
    return value


class SubscriptionRepository:
    def __init__(self, plans: Collection, accounts: Collection):
        self.plans = plans
        self.accounts = accounts

    def list_plans(self, published_only: bool) -> list[dict[str, Any]]:
        return restore_utc(list(self.plans.find({"is_published": True} if published_only else {}, {"_id": 0})
                    .sort([("monthly_price_centavos", 1), ("code", 1)])))

    def get_plan(self, code: str) -> dict[str, Any] | None:
        return restore_utc(self.plans.find_one({"code": code}, {"_id": 0}))

    def create_plan(self, doc: dict[str, Any]) -> bool:
        try:
            self.plans.insert_one(dict(doc))
            return True
        except DuplicateKeyError:
            return False

    def update_plan(self, code: str, version: int, fields: dict[str, Any]) -> bool:
        return self.plans.update_one({"code": code, "version": version},
                                     {"$set": fields, "$inc": {"version": 1}}).matched_count == 1

    def get_account(self, user_id: str) -> dict[str, Any]:
        return restore_utc(self.accounts.find_one({"user_id": user_id}, {"_id": 0})) or {
            "user_id": user_id, "version": 0, "current": None, "events": [],
        }

    def get_account_state(self, user_id: str) -> dict[str, Any]:
        return restore_utc(self.accounts.find_one({"user_id": user_id}, {"_id": 0, "version": 1, "current": 1, "paid": 1})) or {
            "version": 0, "current": None,
        }

    def paid_states(self, user_ids: list[str], mode: PaymentMode) -> dict[str, Any]:
        return {doc["user_id"]: restore_utc(doc["paid"][mode]) for doc in self.accounts.find(
            {"user_id": {"$in": user_ids}, f"paid.{mode}": {"$exists": True}},
            {"_id": 0, "user_id": 1, f"paid.{mode}": 1},
        )}

    def serialize_appliance_creation(
        self, user_id: str, create: Callable[[ClientSession, dict[str, Any]], T],
    ) -> T:
        # Updating the same account document serializes concurrent adds and plan
        # changes. The count and appliance insert commit in this transaction.
        self.ensure_account(user_id)

        def transaction(session: ClientSession) -> T:
            account = self.accounts.find_one_and_update(
                {"user_id": user_id}, {"$inc": {"appliance_creation_revision": 1}},
                projection={"_id": 0, "current": 1, "paid": 1}, return_document=ReturnDocument.AFTER, session=session,
            )
            if account is None:
                raise LookupError("Subscription account disappeared during appliance creation")
            return create(session, restore_utc(account))

        with self.accounts.database.client.start_session() as session:
            return session.with_transaction(transaction)

    def ensure_account(self, user_id: str) -> None:
        try:
            self.accounts.update_one({"user_id": user_id}, {"$setOnInsert": {
                "user_id": user_id, "version": 0, "current": None, "events": [],
            }}, upsert=True)
        except DuplicateKeyError:
            # A concurrent first request already initialized this account.
            pass

    def delete_all_by_user(self, user_id: str) -> int:
        """Demo records follow the existing household-account deletion policy."""
        return self.accounts.delete_many({"user_id": user_id}).deleted_count

    def append_event(self, user_id: str, version: int, event: dict[str, Any], current: dict[str, Any]) -> bool:
        # State, receipt and simulated payment commit together. A stale request
        # cannot overwrite a cancellation/renewal or add a second payment.
        result = self.accounts.update_one({"user_id": user_id, "version": version}, {
            "$set": {"current": current}, "$push": {"events": event}, "$inc": {"version": 1},
        })
        return result.matched_count == 1
