"""
Help & support endpoints for signed-in households
"""

from typing import Annotated, List
from fastapi import APIRouter, Depends, status

from app.dependencies.auth import get_current_user
from app.dependencies.services import get_support_service
from app.schemas.auth import User
from app.schemas.support import (
    FeedbackCreate,
    HouseholdTicket,
    HouseholdTicketSummary,
    InquiryCreate,
)
from app.services.support_service import SupportService

router = APIRouter(
    prefix="/support",
    tags=["Help & Support"],
    responses={401: {"description": "Not authenticated"}},
)


@router.post(
    "/feedback",
    response_model=HouseholdTicket,
    status_code=status.HTTP_201_CREATED,
    responses={429: {"description": "Too many messages in the last hour"}},
)
def submit_feedback(
    data: FeedbackCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SupportService, Depends(get_support_service)],
):
    """Send feedback about WattTipid"""
    return service.submit_feedback(current_user, data)


@router.post(
    "/inquiries",
    response_model=HouseholdTicket,
    status_code=status.HTTP_201_CREATED,
    responses={429: {"description": "Too many messages in the last hour"}},
)
def submit_inquiry(
    data: InquiryCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SupportService, Depends(get_support_service)],
):
    """Send a question or concern to the WattTipid team"""
    return service.submit_inquiry(current_user, data)


@router.get(
    "/tickets", response_model=List[HouseholdTicketSummary], status_code=status.HTTP_200_OK
)
def list_my_tickets(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SupportService, Depends(get_support_service)],
):
    """Your own feedback and inquiries"""
    return service.list_own(current_user)


@router.get(
    "/tickets/{ticket_id}",
    response_model=HouseholdTicket,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Not found or not yours"}},
)
def get_my_ticket(
    ticket_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SupportService, Depends(get_support_service)],
):
    """One of your requests with the team's replies"""
    return service.get_own(current_user, ticket_id)
