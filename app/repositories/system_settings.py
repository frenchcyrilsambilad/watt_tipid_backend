"""
System settings repository for the single settings document.
"""

from datetime import datetime, timezone
from typing import Any
from pydantic import ValidationError
from pymongo.collection import Collection
from app.database.models import SystemSettingsInDB

SETTINGS_ID = "global"


class SystemSettingsRepository:
    """Reads and writes the global settings document"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def get(self) -> SystemSettingsInDB:
        """The stored settings, or the defaults if none are saved yet"""
        doc = self.collection.find_one({"id": SETTINGS_ID})
        if not isinstance(doc, dict):
            return SystemSettingsInDB()
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        # MongoDB returns naive datetimes; they are stored as UTC
        for field in ("sessions_revoked_before", "updated_at"):
            value = doc_copy.get(field)
            if isinstance(value, datetime) and value.tzinfo is None:
                doc_copy[field] = value.replace(tzinfo=timezone.utc)
        try:
            return SystemSettingsInDB(**doc_copy)
        except ValidationError:
            # A malformed document must never stop the app from running
            return SystemSettingsInDB()

    def update(self, fields: dict[str, Any]) -> None:
        """Save changed fields, creating the document on first save"""
        self.collection.update_one(
            {"id": SETTINGS_ID}, {"$set": {**fields, "id": SETTINGS_ID}}, upsert=True
        )
