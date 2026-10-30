"""
Electricity rate repository for accessing the electricity_rates collection.
"""

import re
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import ElectricityRateInDB


class ElectricityRateRepository:
    """Encapsulates MongoDB queries and updates for dated electricity rate records"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[ElectricityRateInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        return ElectricityRateInDB(**doc_copy)

    def list_rates(self) -> List[ElectricityRateInDB]:
        """All rate records, grouped by provider and newest first"""
        cursor = self.collection.find({}).sort([("provider", 1), ("effective_from", -1)])
        return [rate for doc in cursor if (rate := self._to_model(doc))]

    def get_by_id(self, rate_id: str) -> Optional[ElectricityRateInDB]:
        """Fetch one rate record"""
        return self._to_model(self.collection.find_one({"id": rate_id}))

    def find_provider_name(self, provider: str) -> Optional[str]:
        """Return the stored spelling of a provider name, ignoring case"""
        pattern = {"$regex": f"^{re.escape(provider)}$", "$options": "i"}
        doc = self.collection.find_one({"provider": pattern}, {"provider": 1})
        return doc["provider"] if doc else None

    def exists(self, provider: str, effective_from: str, exclude_id: Optional[str] = None) -> bool:
        """Whether a provider already has a rate starting on that date"""
        query: dict[str, Any] = {"provider": provider, "effective_from": effective_from}
        if exclude_id:
            query["id"] = {"$ne": exclude_id}
        return self.collection.count_documents(query, limit=1) > 0

    def create(self, rate: ElectricityRateInDB) -> None:
        """Insert a new rate record"""
        doc = rate.model_dump()
        doc.update(rate.mongo_source())
        self.collection.insert_one(doc)

    def update(self, rate_id: str, fields: dict[str, Any]) -> bool:
        """Set fields on a rate record"""
        result = self.collection.update_one({"id": rate_id}, {"$set": fields})
        return result.modified_count > 0

    def delete(self, rate_id: str) -> bool:
        """Permanently delete a rate record"""
        result = self.collection.delete_one({"id": rate_id})
        return result.deleted_count > 0
