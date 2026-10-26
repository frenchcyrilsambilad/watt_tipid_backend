"""
Saving Tip repository for accessing the saving_tips collection.
"""

from datetime import datetime, timezone
from typing import Optional, List
from pymongo.collection import Collection
from app.database.models import SavingTipInDB, TipStatus


class SavingTipRepository:
    """Encapsulates MongoDB queries and updates for user saving tips"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[SavingTipInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        return SavingTipInDB(**doc_copy)

    def get_user_tips(self, user_id: str) -> List[SavingTipInDB]:
        """Fetch all visible (non-deleted) saving tips for a user"""
        cursor = self.collection.find(
            {"user_id": user_id, "status": {"$ne": "deleted"}}
        )
        tips = []
        for doc in cursor:
            tip = self._to_model(doc)
            if tip is not None:
                tips.append(tip)
        return tips

    def get_tips_by_session(self, session_id: str, user_id: str) -> List[SavingTipInDB]:
        """Fetch all saving tips generated for a specific analysis session"""
        cursor = self.collection.find(
            {"session_id": session_id, "user_id": user_id, "status": {"$ne": "deleted"}}
        )
        tips = []
        for doc in cursor:
            tip = self._to_model(doc)
            if tip is not None:
                tips.append(tip)
        return tips

    def get_by_id_and_user(self, tip_id: str, user_id: str) -> Optional[SavingTipInDB]:
        """Fetch a specific saving tip by id and verify ownership"""
        doc = self.collection.find_one({"id": tip_id, "user_id": user_id})
        return self._to_model(doc)

    def create_tips(self, tips: List[SavingTipInDB]) -> None:
        """Bulk insert saving tip records"""
        if not tips:
            return
        for tip in tips:
            # Stable generated IDs make a repeated persistence step harmless.
            self.collection.update_one({"id": tip.id, "user_id": tip.user_id},
                                       {"$setOnInsert": tip.model_dump()}, upsert=True)

    def mark_needs_review(self, tip_id: str, user_id: str, reasons: List[str]) -> None:
        self.collection.update_one({"id": tip_id, "user_id": user_id,
                                    "status": {"$in": ["active", "completed", "outdated"]}}, {
            "$set": {"status": "outdated", "updated_at": datetime.now(timezone.utc)},
            "$addToSet": {"review_reasons": {"$each": reasons}},
        })

    def update_status(self, tip_id: str, user_id: str, status: str) -> bool:
        """Update saving tip status (e.g., active, completed, deleted)"""
        now = datetime.now(timezone.utc)
        result = self.collection.update_one(
            {"id": tip_id, "user_id": user_id},
            {"$set": {"status": status, "updated_at": now}},
        )
        return result.modified_count > 0

    def mark_tips_outdated_by_appliance_id(
        self, appliance_id: str, user_id: str
    ) -> int:
        """Mark all active/completed saving tips for a reconfigured/updated appliance as OUTDATED"""
        now = datetime.now(timezone.utc)
        result = self.collection.update_many(
            {
                "appliance_id": appliance_id,
                "user_id": user_id,
                "status": {"$ne": "deleted"},
            },
            {"$set": {"status": TipStatus.OUTDATED, "updated_at": now}},
        )
        return result.modified_count

    def mark_tips_stale_by_appliance_id(self, appliance_id: str, user_id: str) -> int:
        """Mark all active/completed saving tips for a specific appliance as STALE"""
        now = datetime.now(timezone.utc)
        result = self.collection.update_many(
            {
                "appliance_id": appliance_id,
                "user_id": user_id,
                "status": {"$ne": "deleted"},
            },
            {"$set": {"status": TipStatus.STALE, "updated_at": now}},
        )
        return result.modified_count

    def mark_tips_stale_by_ids(self, tip_ids: List[str], user_id: str) -> None:
        """Mark specified saving tips as STALE"""
        if not tip_ids:
            return
        now = datetime.now(timezone.utc)
        self.collection.update_many(
            {"id": {"$in": tip_ids}, "user_id": user_id, "status": {"$ne": "deleted"}},
            {"$set": {"status": TipStatus.STALE, "updated_at": now}},
        )

    def delete_all_by_user(self, user_id: str) -> int:
        """Permanently delete all saving tips belonging to a user (account deletion)"""
        result = self.collection.delete_many({"user_id": user_id})
        return result.deleted_count
