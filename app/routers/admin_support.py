"""
Admin help & support endpoints: the feedback and inquiry queue (admin role required)
"""

from typing import Annotated, Optional
from fastapi import APIRouter, Depends, Query, status

from app.database.models import TicketKind, TicketStatus
from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_support_service
from app.schemas.auth import User
from app.schemas.support import (
    AdminReplyCreate,
    AdminTicket,
    AdminTicketList,
    SupportSummary,
    TicketStatusUpdate,
)
from app.services.support_service import SupportService

router = APIRouter(
    prefix="/admin/support",
    tags=["Admin/Support"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)

Service = Annotated[SupportService, Depends(get_support_service)]


@router.get("/summary", response_model=SupportSummary, status_code=status.HTTP_200_OK)
def get_support_summary(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Open, in-progress, resolved and closed counts, and the average feedback rating"""
    return service.get_summary()


@router.get("/tickets", response_model=AdminTicketList, status_code=status.HTTP_200_OK)
def list_tickets(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
    kind: Optional[TicketKind] = None,
    ticket_status: Annotated[Optional[TicketStatus], Query(alias="status")] = None,
    search: Annotated[Optional[str], Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Feedback and inquiries from every household"""
    return service.list_tickets(kind, ticket_status, search, page, page_size)


@router.get(
    "/tickets/{ticket_id}",
    response_model=AdminTicket,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Request not found"}},
)
def get_ticket(
    ticket_id: str,
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """A request with its replies and history"""
    return service.get_ticket(ticket_id)


@router.post(
    "/tickets/{ticket_id}/replies",
    response_model=AdminTicket,
    status_code=status.HTTP_201_CREATED,
    responses={404: {"description": "Request not found"}},
)
def reply_to_ticket(
    ticket_id: str,
    data: AdminReplyCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Reply to the household that sent this request"""
    return service.reply(admin, ticket_id, data)


@router.put(
    "/tickets/{ticket_id}/status",
    response_model=AdminTicket,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Request not found"}},
)
def update_ticket_status(
    ticket_id: str,
    data: TicketStatusUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Move a request to another state"""
    return service.change_status(admin, ticket_id, data.status)
