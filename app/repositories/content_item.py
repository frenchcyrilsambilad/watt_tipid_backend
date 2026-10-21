"""
Content item repository for accessing the content_items collection.
"""

from datetime import datetime, timezone
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import ContentItemInDB, ContentType

DATETIME_FIELDS = ("starts_at", "ends_at", "created_at", "updated_at")


class ContentItemRepository:
    """Encapsulates MongoDB queries and updates for admin-managed content"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[ContentItemInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        # MongoDB returns naive datetimes; they are stored as UTC
        for field in DATETIME_FIELDS:
            value = doc_copy.get(field)
            if isinstance(value, datetime) and value.tzinfo is None:
                doc_copy[field] = value.replace(tzinfo=timezone.utc)
        return ContentItemInDB(**doc_copy)

    def _find(self, query: dict[str, Any], limit: int = 0) -> List[ContentItemInDB]:
        cursor = self.collection.find(query).sort(
            [("sort_order", 1), ("created_at", -1)]
        )
        if limit:
            cursor = cursor.limit(limit)
        return [item for doc in cursor if (item := self._to_model(doc))]

    def list_items(self, content_type: Optional[ContentType] = None) -> List[ContentItemInDB]:
        """List all items (published or not), optionally of one type"""
        query = {"type": content_type.value} if content_type else {}
        return self._find(query)

    def list_published(
        self, content_type: ContentType, now: datetime, limit: int
    ) -> List[ContentItemInDB]:
        """List published items of a type; announcements also respect their time window"""
        query: dict[str, Any] = {"type": content_type.value, "is_published": True}
        if content_type == ContentType.ANNOUNCEMENT:
            query["$and"] = [
                {"$or": [{"starts_at": None}, {"starts_at": {"$lte": now}}]},
                {"$or": [{"ends_at": None}, {"ends_at": {"$gt": now}}]},
            ]
        return self._find(query, limit)

    def get_by_id(self, item_id: str) -> Optional[ContentItemInDB]:
        """Fetch one item"""
        return self._to_model(self.collection.find_one({"id": item_id}))

    def create(self, item: ContentItemInDB) -> None:
        """Insert a new item"""
        self.collection.insert_one(item.model_dump(mode="python"))

    def update(self, item_id: str, fields: dict[str, Any]) -> bool:
        """Set fields on an item"""
        result = self.collection.update_one({"id": item_id}, {"$set": fields})
        return result.modified_count > 0

    def delete(self, item_id: str) -> bool:
        """Permanently delete an item"""
        result = self.collection.delete_one({"id": item_id})
        return result.deleted_count > 0

    def count_by_type(self) -> dict[str, dict[str, int]]:
        """Count total and published items per type"""
        counts: dict[str, dict[str, int]] = {
            t.value: {"total": 0, "published": 0} for t in ContentType
        }
        pipeline = [
            {
                "$group": {
                    "_id": "$type",
                    "total": {"$sum": 1},
                    "published": {"$sum": {"$cond": ["$is_published", 1, 0]}},
                }
            }
        ]
        for row in self.collection.aggregate(pipeline):
            if row["_id"] in counts:
                counts[row["_id"]] = {
                    "total": row["total"],
                    "published": row["published"],
                }
        return counts
