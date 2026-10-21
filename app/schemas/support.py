"""
Help & support schemas: household feedback and inquiries, admin tickets and replies
"""

from datetime import datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, Field, field_validator
from app.database.models import TicketKind, TicketStatus, TicketTopic


def _strip(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("This field must be text")
    return value.strip()


class FeedbackCreate(BaseModel):
    """A household's feedback about WattTipid"""

    topic: TicketTopic
    rating: int = Field(..., ge=1, le=5)
    message: str = Field(..., min_length=5, max_length=2000)

    _strip_message = field_validator("message", mode="before")(_strip)


class InquiryCreate(BaseModel):
    """A household's question or concern for the WattTipid team"""

    topic: TicketTopic
    subject: str = Field(..., min_length=3, max_length=120)
    message: str = Field(..., min_length=10, max_length=2000)

    _strip_text = field_validator("subject", "message", mode="before")(_strip)


class HouseholdReply(BaseModel):
    """A team reply as the household sees it (no admin email or id)"""

    author_name: str
    body: str
    created_at: datetime


class HouseholdTicketSummary(BaseModel):
    """One of the household's own requests in their list"""

    id: str
    kind: TicketKind
    topic: TicketTopic
    subject: str
    status: TicketStatus
    reply_count: int
    has_unread_reply: bool
    created_at: datetime
    updated_at: datetime


class HouseholdTicket(HouseholdTicketSummary):
    """One of the household's own requests with the team's replies"""

    message: str
    rating: Optional[int] = None
    replies: List[HouseholdReply]


class AdminTicketSummary(BaseModel):
    """A ticket in the admin queue"""

    id: str
    kind: TicketKind
    topic: TicketTopic
    subject: str
    message_preview: str
    rating: Optional[int] = None
    status: TicketStatus
    user_id: str
    user_email: str
    user_name: str
    reply_count: int
    created_at: datetime
    updated_at: datetime


class AdminTicketList(BaseModel):
    """Paginated admin queue"""

    items: List[AdminTicketSummary]
    total: int
    page: int
    page_size: int


class AdminReply(BaseModel):
    """A reply as admins see it"""

    id: str
    author_id: str
    author_name: str
    body: str
    created_at: datetime


class AdminTicketEvent(BaseModel):
    """A status change in the ticket history"""

    from_status: Optional[TicketStatus] = None
    to_status: TicketStatus
    actor_label: str
    at: datetime


class AdminTicket(BaseModel):
    """A full ticket for admins: message, replies and history"""

    id: str
    kind: TicketKind
    topic: TicketTopic
    subject: str
    message: str
    rating: Optional[int] = None
    status: TicketStatus
    user_id: str
    user_email: str
    user_name: str
    has_unread_reply: bool
    replies: List[AdminReply]
    history: List[AdminTicketEvent]
    created_at: datetime
    updated_at: datetime


class AdminReplyCreate(BaseModel):
    """An admin reply, optionally moving the ticket to a new state"""

    body: str = Field(..., min_length=1, max_length=2000)
    status: Optional[TicketStatus] = None

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        """Trim and reject a blank reply"""
        value = value.strip()
        if not value:
            raise ValueError("Write a reply before sending")
        return value


class TicketStatusUpdate(BaseModel):
    """Move a ticket to another state"""

    status: TicketStatus


class SupportSummary(BaseModel):
    """Queue counts for the admin dashboard"""

    by_status: Dict[str, int]
    by_kind: Dict[str, int]
    average_rating: Optional[float] = None
    rated_feedback: int
