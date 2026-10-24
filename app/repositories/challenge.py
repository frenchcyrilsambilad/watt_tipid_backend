"""Household-scoped challenge storage; unique indexes serialize starts."""

from typing import Any
from pymongo import ReturnDocument
from pymongo.collection import Collection


class ChallengeRepository:
    def __init__(self, collection: Collection):
        self.collection = collection

    def get(self, user_id: str, challenge_id: str) -> dict[str, Any] | None:
        return self.collection.find_one({"id": challenge_id, "user_id": user_id})

    def get_request(self, user_id: str, request_id: str) -> dict[str, Any] | None:
        return self.collection.find_one({"user_id": user_id, "request_id": request_id})

    def list_for_user(self, user_id: str, limit: int, offset: int) -> list[dict[str, Any]]:
        return list(self.collection.find({"user_id": user_id}).sort(
            [("started_at", -1), ("id", -1)]).skip(offset).limit(limit))

    def create(self, doc: dict[str, Any]) -> None:
        self.collection.insert_one(doc)

    def close(self, user_id: str, challenge_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        return self.collection.find_one_and_update(
            {"id": challenge_id, "user_id": user_id, "is_open": True, "status": "active"},
            {"$set": {**fields, "is_open": False}}, return_document=ReturnDocument.AFTER,
        )

    def delete_all_by_user(self, user_id: str) -> int:
        return self.collection.delete_many({"user_id": user_id}).deleted_count
