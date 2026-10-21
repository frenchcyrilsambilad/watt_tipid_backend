"""
Support ticket repository: household feedback and inquiries with admin replies.
"""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pymongo.collection import Collection
from app.database.models import (
    SupportTicketInDB,
    TicketEvent,
    TicketKind,
    TicketReply,
    TicketStatus,
)


def _as_utc(value: Any) -> Any:
    """MongoDB returns naive datetimes; they are stored as UTC"""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class SupportTicketRepository:
    """Encapsulates MongoDB queries and updates for support tickets"""

    def __init__(self, collection: Collection):
        self.collection = collection

    def _to_model(self, doc: Optional[dict]) -> Optional[SupportTicketInDB]:
        if not isinstance(doc, dict):
            return None
        doc_copy = dict(doc)
        doc_copy.pop("_id", None)
        for field in ("created_at", "updated_at"):
            doc_copy[field] = _as_utc(doc_copy.get(field))
        doc_copy["replies"] = [
            {**r, "created_at": _as_utc(r.get("created_at"))} for r in doc_copy.get("replies", [])
        ]
        doc_copy["history"] = [
            {**e, "at": _as_utc(e.get("at"))} for e in doc_copy.get("history", [])
        ]
        return SupportTicketInDB(**doc_copy)

    def _find(self, query: Dict[str, Any], skip: int = 0, limit: int = 0) -> List[SupportTicketInDB]:
        cursor = self.collection.find(query).sort("updated_at", -1).skip(skip)
        if limit:
            cursor = cursor.limit(limit)
        return [t for doc in cursor if (t := self._to_model(doc))]

    # --- Household ----------------------------------------------------------

    def create(self, ticket: SupportTicketInDB) -> None:
        """Insert a new ticket"""
        self.collection.insert_one(ticket.model_dump())

    def get_for_user(self, ticket_id: str, user_id: str) -> Optional[SupportTicketInDB]:
        """A ticket only if it belongs to this household"""
        return self._to_model(self.collection.find_one({"id": ticket_id, "user_id": user_id}))

    def list_for_user(self, user_id: str, limit: int) -> List[SupportTicketInDB]:
        """A household's own tickets, most recently updated first"""
        return self._find({"user_id": user_id}, limit=limit)

    def count_created_since(self, user_id: str, since: datetime) -> int:
        """How many tickets a household sent since a time (spam limit)"""
        return self.collection.count_documents({"user_id": user_id, "created_at": {"$gte": since}})

    def mark_read(self, ticket_id: str, user_id: str) -> None:
        """The household has seen the latest reply"""
        self.collection.update_one(
            {"id": ticket_id, "user_id": user_id}, {"$set": {"has_unread_reply": False}}
        )

    def delete_all_by_user(self, user_id: str) -> int:
        """Permanently delete all of a household's tickets (account deletion)"""
        return self.collection.delete_many({"user_id": user_id}).deleted_count

    # --- Admin --------------------------------------------------------------

    @staticmethod
    def build_filter(
        kind: Optional[TicketKind], status: Optional[TicketStatus], search: Optional[str]
    ) -> Dict[str, Any]:
        """Admin queue filters"""
        query: Dict[str, Any] = {}
        if kind:
            query["kind"] = kind.value
        if status:
            query["status"] = status.value
        if search and search.strip():
            pattern = {"$regex": re.escape(search.strip()), "$options": "i"}
            query["$or"] = [
                {"subject": pattern},
                {"message": pattern},
                {"user_email": pattern},
                {"user_name": pattern},
            ]
        return query

    def list_tickets(self, query: Dict[str, Any], skip: int, limit: int) -> List[SupportTicketInDB]:
        """Tickets matching a query, most recently updated first"""
        return self._find(query, skip=skip, limit=limit)

    def count(self, query: Dict[str, Any]) -> int:
        """Number of tickets matching a query"""
        return self.collection.count_documents(query)

    def get_by_id(self, ticket_id: str) -> Optional[SupportTicketInDB]:
        """Any ticket (admins only)"""
        return self._to_model(self.collection.find_one({"id": ticket_id}))

    def add_reply(
        self,
        ticket_id: str,
        reply: TicketReply,
        new_status: Optional[TicketStatus] = None,
        event: Optional[TicketEvent] = None,
    ) -> None:
        """Attach a reply (and optional status change) to its ticket"""
        update: Dict[str, Any] = {
            "$push": {"replies": reply.model_dump()},
            "$set": {"has_unread_reply": True, "updated_at": reply.created_at},
        }
        if new_status and event:
            update["$set"]["status"] = new_status.value
            update["$push"]["history"] = event.model_dump()
        self.collection.update_one({"id": ticket_id}, update)

    def set_status(self, ticket_id: str, new_status: TicketStatus, event: TicketEvent) -> None:
        """Move a ticket to another state and record it in the history"""
        self.collection.update_one(
            {"id": ticket_id},
            {
                "$set": {"status": new_status.value, "updated_at": event.at},
                "$push": {"history": event.model_dump()},
            },
        )

    def summary(self) -> Dict[str, Any]:
        """Counts per status and kind, and the average feedback rating"""
        by_status = {s.value: 0 for s in TicketStatus}
        by_kind = {k.value: 0 for k in TicketKind}
        for row in self.collection.aggregate(
            [{"$group": {"_id": {"status": "$status", "kind": "$kind"}, "n": {"$sum": 1}}}]
        ):
            key = row["_id"]
            if key.get("status") in by_status:
                by_status[key["status"]] += row["n"]
            if key.get("kind") in by_kind:
                by_kind[key["kind"]] += row["n"]
        ratings = list(
            self.collection.aggregate(
                [
                    {"$match": {"kind": TicketKind.FEEDBACK.value, "rating": {"$ne": None}}},
                    {"$group": {"_id": None, "avg": {"$avg": "$rating"}, "n": {"$sum": 1}}},
                ]
            )
        )
        return {
            "by_status": by_status,
            "by_kind": by_kind,
            "average_rating": round(ratings[0]["avg"], 2) if ratings else None,
            "rated_feedback": ratings[0]["n"] if ratings else 0,
        }
