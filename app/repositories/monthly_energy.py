"""
Monthly energy repository for accessing the monthly_energy collection.
"""

from datetime import datetime, timezone
from uuid import uuid4
from typing import Any, Optional, List
from pymongo.collection import Collection
from fastapi import HTTPException
from app.database.models import MonthlyEnergyInDB
from app.utils.bill_history import merge_bill_history


class MonthlyEnergyRepository:
    """Encapsulates MongoDB queries for historical monthly energy trends"""

    def __init__(self, collection: Collection, bills: Collection | None = None):
        self.collection = collection
        self.bills = bills

    def _saved_bill(self, user_id: str, month: str) -> Optional[dict]:
        return self.bills.find_one({"user_id": user_id, "billing_month": month}) if self.bills is not None else None

    def _to_model(self, doc: Optional[dict]) -> Optional[MonthlyEnergyInDB]:
        if not doc:
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        return MonthlyEnergyInDB(**doc_copy)

    def get_user_trends(self, user_id: str) -> List[MonthlyEnergyInDB]:
        """Fetch historical monthly energy trends for a user, sorted by month"""
        cursor = self.collection.find({"user_id": user_id}).sort("month", 1)
        bills: list[dict[str, Any]] = list(self.bills.find({"user_id": user_id})) if self.bills is not None else []
        rows = merge_bill_history(cursor, bills)
        trends = []
        for doc in rows:
            t = self._to_model(doc)
            if t is not None:
                trends.append(t)
        return trends

    def get_trend(self, user_id: str, month: str) -> Optional[MonthlyEnergyInDB]:
        """Fetch one monthly energy record for a user"""
        bill = self._saved_bill(user_id, month)
        if bill:
            return self._to_model(merge_bill_history([], [bill])[0])
        return self._to_model(self.collection.find_one({"user_id": user_id, "month": month}))

    def upsert_trend(
        self,
        user_id: str,
        month: str,
        kwh: float,
        cost_php: float,
        rate_php_kwh: Optional[float] = None,
        source_bill_id: Optional[str] = None,
    ) -> MonthlyEnergyInDB:
        """Create or update a monthly energy record for a user"""
        bill = self._saved_bill(user_id, month)
        if source_bill_id is not None and self.bills is not None and (not bill or bill["id"] != source_bill_id):
            raise HTTPException(409, "The bill changed before its chart snapshot could be saved.")
        if bill:
            if source_bill_id != bill["id"]:
                raise HTTPException(409, "This month has a saved bill. Correct it in My Bills instead of editing chart history.")
            # Use the latest canonical values, even if an older save finishes its mirror write later.
            kwh, cost_php = bill["kwh"], bill["amount_due_php"]
            rate_php_kwh = cost_php / kwh
        now = datetime.now(timezone.utc)
        existing = self.collection.find_one({"user_id": user_id, "month": month})
        record_id = (
            existing.get("id")
            if existing and isinstance(existing.get("id"), str)
            else str(uuid4())
        )
        created_at_val = existing.get("created_at") if existing else now
        if isinstance(created_at_val, datetime):
            created_at_dt = created_at_val
        else:
            created_at_dt = now

        doc = {
            "id": record_id,
            "user_id": user_id,
            "month": month,
            "kwh": float(kwh),
            "cost_php": float(cost_php),
            "rate_php_kwh": float(rate_php_kwh) if rate_php_kwh is not None else None,
            "created_at": created_at_dt,
            "source_bill_id": source_bill_id,
            "source_bill_updated_at": bill.get("updated_at") if bill else None,
        }
        query: dict[str, Any] = {"user_id": user_id, "month": month}
        if bill and bill.get("updated_at") is not None:
            query["$or"] = [
                {"source_bill_updated_at": None},
                {"source_bill_updated_at": {"$lte": bill["updated_at"]}},
            ]
        self.collection.update_one(
            query,
            {"$set": doc},
            upsert=True,
        )

        return MonthlyEnergyInDB(
            id=record_id,
            user_id=user_id,
            month=month,
            kwh=float(kwh),
            cost_php=float(cost_php),
            rate_php_kwh=float(rate_php_kwh) if rate_php_kwh is not None else None,
            created_at=created_at_dt,
            source_bill_id=source_bill_id,
        )

    def delete_trend(self, user_id: str, month: str) -> bool:
        """Delete a monthly energy record for a user"""
        if self._saved_bill(user_id, month):
            raise HTTPException(409, "This month has a saved bill. Manage it in My Bills instead of deleting chart history.")
        result = self.collection.delete_one({"user_id": user_id, "month": month})
        return result.deleted_count > 0

    def delete_all_by_user(self, user_id: str) -> int:
        """Permanently delete all monthly energy records belonging to a user (account deletion)"""
        result = self.collection.delete_many({"user_id": user_id})
        return result.deleted_count
