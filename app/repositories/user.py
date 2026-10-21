"""
User repository for accessing the users collection.
"""

import re
from datetime import datetime
from typing import Optional, Any, List
from pymongo.collection import Collection
from app.database.models import UserInDB, UserRole
from app.schemas.household import HouseholdProfile


class UserRepository:
    """Encapsulates MongoDB queries and updates for user profiles"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[UserInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        # Handle cases where settings is stored as None
        if doc_copy.get("settings") is None:
            doc_copy.pop("settings", None)
        return UserInDB(**doc_copy)

    def get_by_id(self, user_id: str) -> Optional[UserInDB]:
        """Fetch user by id"""
        doc = self.collection.find_one({"id": user_id})
        return self._to_model(doc)

    def get_by_email(self, email: str) -> Optional[UserInDB]:
        """Fetch user by email address"""
        doc = self.collection.find_one({"email": email})
        return self._to_model(doc)

    def get_by_google_id(self, google_id: str) -> Optional[UserInDB]:
        """Fetch user by Google sub ID"""
        doc = self.collection.find_one({"google_id": google_id})
        return self._to_model(doc)

    def link_google_account(
        self, user_id: str, google_id: str, email_verified_at: Optional[datetime] = None
    ) -> bool:
        """Link Google sub ID to an existing user and update email_verified_at if provided"""
        update_doc: dict[str, Any] = {"google_id": google_id}
        if email_verified_at is not None:
            update_doc["email_verified_at"] = email_verified_at
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": update_doc},
        )
        return result.modified_count > 0

    def create_user(self, user: UserInDB) -> None:
        """Insert a new user document"""
        self.collection.insert_one(user.model_dump())

    def update_profile(self, user_id: str, first_name: str, last_name: str) -> bool:
        """Update user first name and last name"""
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": {"first_name": first_name, "last_name": last_name}},
        )
        return result.modified_count > 0

    def save_household_profile(self, user_id: str, profile: HouseholdProfile) -> bool:
        """Update only the authenticated owner's existing account, including legacy location."""
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": {
                "household_profile": profile.model_dump(),
                "barangay_city": f"{profile.barangay}, {profile.city}",
            }},
        )
        return result.matched_count > 0

    def update_email(self, user_id: str, email: str) -> bool:
        """Update user email address"""
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": {"email": email}},
        )
        return result.modified_count > 0

    def update_password(self, user_id: str, password_hash: str) -> bool:
        """Update user password hash"""
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": {"password": password_hash}},
        )
        return result.modified_count > 0

    def update_settings(self, user_id: str, rate: float) -> bool:
        """Update user settings nested fields"""
        result = self.collection.update_one(
            {"id": user_id},
            {"$set": {"settings.electricity_rate_php_kwh": rate}},
        )
        return result.modified_count > 0

    @staticmethod
    def build_admin_filter(
        search: Optional[str] = None,
        role: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Build a users query from admin list filters"""
        query: dict[str, Any] = {}
        if search:
            pattern = {"$regex": re.escape(search.strip()), "$options": "i"}
            query["$or"] = [
                {"email": pattern},
                {"first_name": pattern},
                {"last_name": pattern},
            ]
        if role == UserRole.ADMIN.value:
            query["role"] = UserRole.ADMIN.value
        elif role == UserRole.USER.value:
            # Documents created before roles existed have no role field
            query["role"] = {"$ne": UserRole.ADMIN.value}
        if is_active is not None:
            query["is_active"] = is_active
        return query

    def list_users(self, query: dict[str, Any], skip: int, limit: int) -> List[UserInDB]:
        """List users matching a query, newest first"""
        cursor = (
            self.collection.find(query).sort("created_at", -1).skip(skip).limit(limit)
        )
        return [user for doc in cursor if (user := self._to_model(doc))]

    def count_users(self, query: dict[str, Any]) -> int:
        """Count users matching a query"""
        return self.collection.count_documents(query)

    def update_fields(self, user_id: str, fields: dict[str, Any]) -> bool:
        """Set arbitrary top-level fields on a user document"""
        if not fields:
            return False
        result = self.collection.update_one({"id": user_id}, {"$set": fields})
        return result.modified_count > 0

    def delete_user(self, user_id: str) -> bool:
        """Permanently delete a user document"""
        result = self.collection.delete_one({"id": user_id})
        return result.deleted_count > 0
