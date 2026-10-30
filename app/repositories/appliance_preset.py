"""
Appliance preset repository for accessing the appliance_presets collection.
"""

import re
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import AppliancePresetInDB


class AppliancePresetRepository:
    """Encapsulates MongoDB queries and updates for admin-managed appliance presets"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[AppliancePresetInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        return AppliancePresetInDB(**doc_copy)

    def list_presets(self, active_only: bool = False) -> List[AppliancePresetInDB]:
        """List presets ordered by category then name"""
        query = {"is_active": True} if active_only else {}
        cursor = self.collection.find(query).sort([("category", 1), ("name", 1)])
        return [preset for doc in cursor if (preset := self._to_model(doc))]

    def get_by_id(self, preset_id: str) -> Optional[AppliancePresetInDB]:
        """Fetch one preset"""
        return self._to_model(self.collection.find_one({"id": preset_id}))

    def get_by_name(self, name: str) -> Optional[AppliancePresetInDB]:
        """Fetch a preset by name, ignoring case"""
        pattern = {"$regex": f"^{re.escape(name)}$", "$options": "i"}
        return self._to_model(self.collection.find_one({"name": pattern}))

    def create(self, preset: AppliancePresetInDB) -> None:
        """Insert a new preset"""
        doc = preset.model_dump()
        doc.update(preset.mongo_source())
        self.collection.insert_one(doc)

    def update(self, preset_id: str, fields: dict[str, Any]) -> bool:
        """Set fields on a preset"""
        result = self.collection.update_one({"id": preset_id}, {"$set": fields})
        return result.modified_count > 0

    def delete(self, preset_id: str) -> bool:
        """Permanently delete a preset (households keep their own appliance copies)"""
        result = self.collection.delete_one({"id": preset_id})
        return result.deleted_count > 0
