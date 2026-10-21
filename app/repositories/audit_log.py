"""
Audit log repository: a record of admin actions and security events.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import AuditCategory, AuditLogInDB
from app.schemas.auth import User

logger = logging.getLogger(__name__)


class AuditLogRepository:
    """Writes and lists audit log entries"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def record(
        self,
        actor: Optional[User],
        category: AuditCategory,
        action: str,
        summary: str,
        target_id: Optional[str] = None,
    ) -> None:
        """Add an entry. A logging failure never blocks the action itself."""
        entry = AuditLogInDB(
            id=str(uuid.uuid4()),
            category=category,
            action=action,
            summary=summary,
            actor_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            target_id=target_id,
        )
        try:
            self.collection.insert_one(entry.model_dump())
        except Exception:  # pylint: disable=broad-except
            logger.exception("Failed to write audit log entry %s", action)

    @staticmethod
    def _to_model(doc: dict[str, Any]) -> AuditLogInDB:
        created_at = doc.get("created_at")
        # MongoDB returns naive datetimes; they are stored as UTC
        if isinstance(created_at, datetime) and created_at.tzinfo is None:
            doc = {**doc, "created_at": created_at.replace(tzinfo=timezone.utc)}
        return AuditLogInDB(**doc)

    @staticmethod
    def _query(category: Optional[AuditCategory]) -> dict[str, Any]:
        return {"category": category.value} if category else {}

    def list_entries(
        self, category: Optional[AuditCategory], skip: int, limit: int
    ) -> List[AuditLogInDB]:
        """Entries newest first"""
        cursor = (
            self.collection.find(self._query(category), {"_id": 0})
            .sort("created_at", -1)
            .skip(skip)
            .limit(limit)
        )
        return [self._to_model(doc) for doc in cursor]

    def count(self, category: Optional[AuditCategory]) -> int:
        """Number of entries"""
        return self.collection.count_documents(self._query(category))

    def latest(self, category: AuditCategory) -> Optional[AuditLogInDB]:
        """The newest entry in a category"""
        doc = self.collection.find_one(
            self._query(category), {"_id": 0}, sort=[("created_at", -1)]
        )
        return self._to_model(doc) if isinstance(doc, dict) else None
