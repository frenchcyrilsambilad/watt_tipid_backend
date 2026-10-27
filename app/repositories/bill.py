"""
Bill repository for accessing the bills collection.
"""

from datetime import datetime, timezone
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import BillInDB


class BillRepository:
    """Encapsulates MongoDB queries and updates for household bills"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[BillInDB]:
        if not isinstance(doc, dict):
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        # MongoDB returns naive datetimes; they are stored as UTC
        for field in ("created_at", "updated_at"):
            value = doc_copy.get(field)
            if isinstance(value, datetime) and value.tzinfo is None:
                doc_copy[field] = value.replace(tzinfo=timezone.utc)
        return BillInDB(**doc_copy)

    def list_for_user(self, user_id: str) -> List[BillInDB]:
        """A household's bills, newest billing month first"""
        cursor = self.collection.find({"user_id": user_id}).sort("billing_month", -1)
        return [bill for doc in cursor if (bill := self._to_model(doc))]

    def get_for_user(self, bill_id: str, user_id: str) -> Optional[BillInDB]:
        """A bill only if it belongs to this household"""
        return self._to_model(self.collection.find_one({"id": bill_id, "user_id": user_id}))

    def get_by_month(self, user_id: str, billing_month: str) -> Optional[BillInDB]:
        """The household's bill for a billing month, if any"""
        return self._to_model(
            self.collection.find_one({"user_id": user_id, "billing_month": billing_month})
        )

    def create(self, bill: BillInDB) -> None:
        """Insert a new bill"""
        self.collection.insert_one(bill.model_dump())

    def replace(self, bill_id: str, fields: dict[str, Any], user_id: str,
                expected_updated_at: datetime) -> bool:
        """Overwrite a bill's details (same household and month)"""
        return self.collection.update_one({"id": bill_id, "user_id": user_id,
                                            "updated_at": expected_updated_at}, {"$set": fields}).matched_count == 1

    def delete_for_user(self, bill_id: str, user_id: str, expected_updated_at: datetime | None = None) -> bool:
        """Delete one of the household's bills"""
        query: dict[str, Any] = {"id": bill_id, "user_id": user_id}
        if expected_updated_at is not None:
            query["updated_at"] = expected_updated_at
        return self.collection.delete_one(query).deleted_count > 0

    def delete_all_by_user(self, user_id: str) -> int:
        """Permanently delete all of a household's bills (account deletion)"""
        return self.collection.delete_many({"user_id": user_id}).deleted_count
