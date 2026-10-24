"""Conversation writes use one atomic MongoDB document per conversation.

The bounded document keeps the lock, idempotency record and completed turn in
one place, so publishing an answer never needs a multi-document transaction.
"""

from datetime import datetime, timedelta
from typing import Any
from pymongo import ReturnDocument
from pymongo.collection import Collection

MAX_TURNS = 100


class ConversationRepository:
    def __init__(self, collection: Collection):
        self.collection = collection

    def create(self, document: dict[str, Any]) -> None:
        self.collection.insert_one(document)

    def get(self, user_id: str, conversation_id: str) -> dict[str, Any] | None:
        return self.collection.find_one({
            "id": conversation_id, "user_id": user_id, "deleted": False,
        })

    def list_for_user(self, user_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        return list(self.collection.find(
            {"user_id": user_id, "deleted": False}, {"turns": 0, "pending": 0},
        ).sort([("updated_at", -1), ("id", -1)]).skip(offset).limit(limit))

    def claim(self, user_id: str, conversation_id: str, token: str,
              now: datetime) -> dict[str, Any] | None:
        # Lease exceeds the 90-second generation timeout. An expired worker
        # cannot commit a response after a new worker takes ownership.
        return self.collection.find_one_and_update({
            "id": conversation_id, "user_id": user_id, "deleted": False,
            "$or": [{"lock_until": {"$lte": now}}, {"lock_until": {"$exists": False}}],
        }, {"$set": {"lock_token": token, "lock_until": now + timedelta(minutes=5)}},
            return_document=ReturnDocument.BEFORE)

    def set_pending(self, user_id: str, conversation_id: str, token: str,
                    pending: dict[str, Any]) -> bool:
        return self.collection.update_one({
            "id": conversation_id, "user_id": user_id, "deleted": False, "lock_token": token,
        }, {"$set": {"pending": pending}}).matched_count == 1

    def append_turn(self, user_id: str, conversation_id: str, token: str,
                    turn: dict[str, Any]) -> bool:
        return self.collection.update_one({
            "id": conversation_id, "user_id": user_id, "deleted": False,
            "lock_token": token, "turn_count": {"$lt": MAX_TURNS},
        }, {"$push": {"turns": turn}, "$inc": {"turn_count": 1},
            "$set": {"updated_at": turn["finished_at"]}, "$unset": {"pending": ""}},
        ).matched_count == 1

    def release(self, user_id: str, conversation_id: str, token: str) -> None:
        self.collection.update_one({"id": conversation_id, "user_id": user_id,
                                    "lock_token": token},
                                   {"$unset": {"lock_token": "", "lock_until": ""}})

    def delete(self, user_id: str, conversation_id: str, now: datetime) -> bool:
        # Keep a tombstone so an in-flight worker cannot resurrect the chat.
        return self.collection.update_one({
            "id": conversation_id, "user_id": user_id, "deleted": False,
            "$or": [{"lock_until": {"$lte": now}}, {"lock_until": {"$exists": False}}],
        }, {"$set": {"deleted": True, "title": "Deleted", "turns": [], "turn_count": 0},
            "$unset": {"pending": "", "lock_token": "", "lock_until": ""}},
        ).matched_count == 1

    def delete_all_by_user(self, user_id: str) -> int:
        return self.collection.delete_many({"user_id": user_id}).deleted_count
