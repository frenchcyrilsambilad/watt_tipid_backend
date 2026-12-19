"""
Read-only report repository: household records across collections for admin reports.
"""

from datetime import datetime
from typing import Any, List, Optional
from pymongo.collection import Collection
from app.database.models import UserRole
from app.utils.bill_history import merge_bill_history


class ReportRepository:
    """Fetches the household records admin reports are calculated from.

    Every query is limited to household accounts (admins are excluded) and,
    when given, to one barangay/city, so report totals reconcile to these records.
    """

    def __init__(
        self,
        users: Collection,
        monthly_energy: Collection,
        appliances: Collection,
        sessions: Collection,
        tips: Collection,
        bills: Collection | None = None,
        subscription_accounts: Collection | None = None,
    ):
        self.users = users
        self.monthly_energy = monthly_energy
        self.appliances = appliances
        self.sessions = sessions
        self.tips = tips
        self.bills = bills
        self.subscription_accounts = subscription_accounts

    def list_subscription_accounts(self, user_ids: List[str], include_events: bool = False) -> List[dict[str, Any]]:
        if self.subscription_accounts is None:
            return []
        projection = {"_id": 0, "user_id": 1, "current": 1}
        if include_events:
            projection["events"] = 1
        return list(self.subscription_accounts.find({"user_id": {"$in": user_ids}}, projection))

    @staticmethod
    def _household_query(location: Optional[str]) -> dict[str, Any]:
        query: dict[str, Any] = {"role": {"$ne": UserRole.ADMIN.value}}
        if location:
            query["barangay_city"] = location
        return query

    def list_households(self, location: Optional[str]) -> List[dict[str, Any]]:
        """Household accounts: id, created_at and is_active"""
        cursor = self.users.find(
            self._household_query(location),
            {"_id": 0, "id": 1, "created_at": 1, "is_active": 1},
        )
        return list(cursor)

    def list_locations(self) -> List[str]:
        """Distinct non-empty barangay/city values of household accounts"""
        values = self.users.distinct("barangay_city", self._household_query(None))
        return sorted(v for v in values if isinstance(v, str) and v.strip())

    def list_monthly_energy(
        self, user_ids: List[str], from_month: str, to_month: str
    ) -> List[dict[str, Any]]:
        """Bill records (user_id, month, kwh, cost_php) within a month range"""
        cursor = self.monthly_energy.find(
            {"user_id": {"$in": user_ids}, "month": {"$gte": from_month, "$lte": to_month}},
            {"_id": 0, "user_id": 1, "month": 1, "kwh": 1, "cost_php": 1},
        )
        bills: list[dict[str, Any]] = list(self.bills.find({"user_id": {"$in": user_ids},
                                 "billing_month": {"$gte": from_month, "$lte": to_month}})) if self.bills is not None else []
        return [{key: row[key] for key in ("user_id", "month", "kwh", "cost_php")}
                for row in merge_bill_history(cursor, bills)]

    def list_active_appliances(self, user_ids: List[str]) -> List[dict[str, Any]]:
        """Current appliance records, including unit quantity when stored"""
        cursor = self.appliances.find(
            {"user_id": {"$in": user_ids}, "is_active": True},
            {"_id": 0, "user_id": 1, "category": 1, "wattage_watts": 1, "daily_usage_hours": 1, "quantity": 1,
             "duty_cycle_percent": 1, "days_per_week": 1},
        )
        return list(cursor)

    def list_sessions(
        self, user_ids: List[str], start: datetime, end: datetime
    ) -> List[dict[str, Any]]:
        """AI analysis sessions (user_id, status, started_at) started in [start, end)"""
        cursor = self.sessions.find(
            {"user_id": {"$in": user_ids}, "started_at": {"$gte": start, "$lt": end}},
            {"_id": 0, "user_id": 1, "status": 1, "started_at": 1},
        )
        return list(cursor)

    def list_tips(
        self, user_ids: List[str], start: datetime, end: datetime
    ) -> List[dict[str, Any]]:
        """Saving tips (generated_at, estimated_monthly_savings) generated in [start, end)"""
        cursor = self.tips.find(
            {"user_id": {"$in": user_ids}, "generated_at": {"$gte": start, "$lt": end}},
            {"_id": 0, "generated_at": 1, "estimated_monthly_savings": 1},
        )
        return list(cursor)
