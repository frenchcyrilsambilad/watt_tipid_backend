"""Atomic per-household generation lease, publication pointer and cooldown."""

from datetime import datetime, timedelta
from typing import Any
from pymongo import ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

LEASE_SECONDS = 180


class SavingTipGuardRepository:
    def __init__(self, collection: Collection):
        self.collection = collection

    def get(self, user_id: str) -> dict[str, Any] | None:
        return self.collection.find_one({"_id": user_id})

    def initialize(self, user_id: str, completed_id: str | None,
                   next_allowed: datetime | None) -> None:
        try:
            self.collection.update_one({"_id": user_id}, {"$setOnInsert": {
                "published_session_id": completed_id, "next_allowed_at": next_allowed,
            }}, upsert=True)
        except DuplicateKeyError:
            pass  # Another request initialized the same household's guard.

    def claim(self, user_id: str, session_id: str, now: datetime) -> bool:
        return self.collection.find_one_and_update({
            "_id": user_id,
            "$and": [
                {"$or": [{"lock_until": {"$exists": False}}, {"lock_until": {"$lte": now}}]},
                {"$or": [{"next_allowed_at": None}, {"next_allowed_at": {"$lte": now}}]},
            ],
        }, {"$set": {"session_id": session_id, "state": "queued",
                     "lock_until": now + timedelta(seconds=LEASE_SECONDS)}},
            return_document=ReturnDocument.AFTER) is not None

    def begin(self, user_id: str, session_id: str, now: datetime) -> bool:
        return self.collection.update_one({"_id": user_id, "session_id": session_id,
                                           "state": "queued", "lock_until": {"$gt": now}},
                                          {"$set": {"state": "running"}}).modified_count == 1

    def owns(self, user_id: str, session_id: str, now: datetime) -> bool:
        return self.collection.find_one({"_id": user_id, "session_id": session_id,
                                          "lock_until": {"$gt": now}}) is not None

    def publish(self, user_id: str, session_id: str, now: datetime,
                next_allowed: datetime) -> bool:
        return self.collection.update_one({"_id": user_id, "session_id": session_id,
                                           "state": "running", "lock_until": {"$gt": now}}, {
            "$set": {"published_session_id": session_id, "next_allowed_at": next_allowed},
            "$unset": {"session_id": "", "lock_until": "", "state": ""},
        }).matched_count == 1

    def release(self, user_id: str, session_id: str) -> None:
        self.collection.update_one({"_id": user_id, "session_id": session_id}, {
            "$unset": {"session_id": "", "lock_until": "", "state": ""},
        })

    def delete_all_by_user(self, user_id: str) -> int:
        return self.collection.delete_one({"_id": user_id}).deleted_count
