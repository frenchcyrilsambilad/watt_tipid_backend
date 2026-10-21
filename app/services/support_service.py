"""
Help & support: household feedback and inquiries, and the admin support queue
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import HTTPException, status

from app.database.models import (
    AuditCategory,
    SupportTicketInDB,
    TicketEvent,
    TicketKind,
    TicketReply,
    TicketStatus,
    TicketTopic,
)
from app.repositories.audit_log import AuditLogRepository
from app.repositories.support_ticket import SupportTicketRepository
from app.schemas.auth import User
from app.schemas.support import (
    AdminReplyCreate,
    AdminTicket,
    AdminTicketList,
    AdminTicketSummary,
    FeedbackCreate,
    HouseholdReply,
    HouseholdTicket,
    HouseholdTicketSummary,
    InquiryCreate,
    SupportSummary,
)

logger = logging.getLogger(__name__)

TICKETS_PER_HOUR = 5
HOUSEHOLD_LIST_LIMIT = 50
PREVIEW_LENGTH = 140

TOPIC_LABELS = {
    TicketTopic.ACCOUNT: "my account",
    TicketTopic.ESTIMATES: "bill estimates",
    TicketTopic.APPLIANCES: "appliances",
    TicketTopic.AI: "AI advisor and tips",
    TicketTopic.TECHNICAL: "something not working",
    TicketTopic.OTHER: "something else",
}
STATUS_LABELS = {
    TicketStatus.OPEN: "Open",
    TicketStatus.IN_PROGRESS: "In progress",
    TicketStatus.RESOLVED: "Resolved",
    TicketStatus.CLOSED: "Closed",
}


class SupportService:
    """Households send feedback and inquiries; admins reply and move them through states"""

    def __init__(self, ticket_repo: SupportTicketRepository, audit_repo: AuditLogRepository):
        self.ticket_repo = ticket_repo
        self.audit = audit_repo

    # --- Household ----------------------------------------------------------

    def _ensure_not_flooding(self, user: User) -> None:
        since = datetime.now(timezone.utc) - timedelta(hours=1)
        if self.ticket_repo.count_created_since(user.id, since) >= TICKETS_PER_HOUR:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="You've sent several messages in the last hour. Please wait before sending another.",
            )

    def _create(
        self,
        user: User,
        kind: TicketKind,
        topic: TicketTopic,
        subject: str,
        message: str,
        rating: Optional[int] = None,
    ) -> HouseholdTicket:
        self._ensure_not_flooding(user)
        now = datetime.now(timezone.utc)
        ticket = SupportTicketInDB(
            id=str(uuid.uuid4()),
            user_id=user.id,
            user_email=user.email,
            user_name=f"{user.first_name} {user.last_name}".strip(),
            kind=kind,
            topic=topic,
            subject=subject,
            message=message,
            rating=rating,
            history=[
                TicketEvent(to_status=TicketStatus.OPEN, actor_id=user.id, actor_label=user.email, at=now)
            ],
            created_at=now,
            updated_at=now,
        )
        self.ticket_repo.create(ticket)
        logger.info("User %s sent %s %s", user.id, kind.value, ticket.id)
        return self._household_ticket(ticket)

    def submit_feedback(self, user: User, data: FeedbackCreate) -> HouseholdTicket:
        """Record a household's feedback"""
        subject = f"{data.rating}-star feedback about {TOPIC_LABELS[data.topic]}"
        return self._create(user, TicketKind.FEEDBACK, data.topic, subject, data.message, data.rating)

    def submit_inquiry(self, user: User, data: InquiryCreate) -> HouseholdTicket:
        """Record a household's question or concern"""
        return self._create(user, TicketKind.INQUIRY, data.topic, data.subject, data.message)

    @staticmethod
    def _household_summary(ticket: SupportTicketInDB) -> HouseholdTicketSummary:
        return HouseholdTicketSummary(
            **ticket.model_dump(include={
                "id", "kind", "topic", "subject", "status", "has_unread_reply", "created_at", "updated_at",
            }),
            reply_count=len(ticket.replies),
        )

    def _household_ticket(self, ticket: SupportTicketInDB) -> HouseholdTicket:
        return HouseholdTicket(
            **self._household_summary(ticket).model_dump(),
            message=ticket.message,
            rating=ticket.rating,
            replies=[
                HouseholdReply(author_name=r.author_name, body=r.body, created_at=r.created_at)
                for r in ticket.replies
            ],
        )

    def list_own(self, user: User) -> List[HouseholdTicketSummary]:
        """The household's own requests"""
        return [
            self._household_summary(t)
            for t in self.ticket_repo.list_for_user(user.id, HOUSEHOLD_LIST_LIMIT)
        ]

    def get_own(self, user: User, ticket_id: str) -> HouseholdTicket:
        """One of the household's own requests; other households' tickets are 404"""
        ticket = self.ticket_repo.get_for_user(ticket_id, user.id)
        if not ticket:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
        if ticket.has_unread_reply:
            self.ticket_repo.mark_read(ticket_id, user.id)
            ticket.has_unread_reply = False
        return self._household_ticket(ticket)

    # --- Admin --------------------------------------------------------------

    def _get_or_404(self, ticket_id: str) -> SupportTicketInDB:
        ticket = self.ticket_repo.get_by_id(ticket_id)
        if not ticket:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
        return ticket

    @staticmethod
    def _admin_ticket(ticket: SupportTicketInDB) -> AdminTicket:
        return AdminTicket(**ticket.model_dump())

    def get_summary(self) -> SupportSummary:
        """Queue counts and average feedback rating"""
        return SupportSummary(**self.ticket_repo.summary())

    def list_tickets(
        self,
        kind: Optional[TicketKind],
        ticket_status: Optional[TicketStatus],
        search: Optional[str],
        page: int,
        page_size: int,
    ) -> AdminTicketList:
        """The admin queue with filters"""
        query = self.ticket_repo.build_filter(kind, ticket_status, search)
        tickets = self.ticket_repo.list_tickets(query, (page - 1) * page_size, page_size)
        items = [
            AdminTicketSummary(
                **t.model_dump(exclude={"message", "replies", "history", "has_unread_reply"}),
                message_preview=t.message if len(t.message) <= PREVIEW_LENGTH
                else t.message[:PREVIEW_LENGTH].rstrip() + "…",
                reply_count=len(t.replies),
            )
            for t in tickets
        ]
        return AdminTicketList(
            items=items, total=self.ticket_repo.count(query), page=page, page_size=page_size
        )

    def get_ticket(self, ticket_id: str) -> AdminTicket:
        """A full ticket with replies and history"""
        return self._admin_ticket(self._get_or_404(ticket_id))

    def reply(self, admin: User, ticket_id: str, data: AdminReplyCreate) -> AdminTicket:
        """Reply to the household that sent the ticket, optionally changing its state"""
        ticket = self._get_or_404(ticket_id)
        now = datetime.now(timezone.utc)
        reply = TicketReply(
            id=str(uuid.uuid4()),
            author_id=admin.id,
            author_name=admin.first_name or "WattTipid team",
            body=data.body,
            created_at=now,
        )
        event = None
        if data.status and data.status != ticket.status:
            event = TicketEvent(
                from_status=ticket.status,
                to_status=data.status,
                actor_id=admin.id,
                actor_label=admin.email,
                at=now,
            )
        self.ticket_repo.add_reply(ticket_id, reply, data.status if event else None, event)
        status_note = f" and marked it {STATUS_LABELS[data.status].lower()}" if event and data.status else ""
        self.audit.record(
            admin,
            AuditCategory.SUPPORT,
            "support.reply",
            f"Replied to {ticket.user_email}'s {ticket.kind.value} \"{ticket.subject}\"{status_note}",
            ticket_id,
        )
        return self._admin_ticket(self._get_or_404(ticket_id))

    def change_status(self, admin: User, ticket_id: str, new_status: TicketStatus) -> AdminTicket:
        """Move a ticket to another state; the change is kept in its history"""
        ticket = self._get_or_404(ticket_id)
        if new_status != ticket.status:
            event = TicketEvent(
                from_status=ticket.status,
                to_status=new_status,
                actor_id=admin.id,
                actor_label=admin.email,
            )
            self.ticket_repo.set_status(ticket_id, new_status, event)
            self.audit.record(
                admin,
                AuditCategory.SUPPORT,
                "support.status",
                f"Marked {ticket.user_email}'s {ticket.kind.value} \"{ticket.subject}\" "
                f"{STATUS_LABELS[new_status].lower()}",
                ticket_id,
            )
        return self._admin_ticket(self._get_or_404(ticket_id))
