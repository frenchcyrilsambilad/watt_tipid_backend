"""
Admin content management endpoints (admin role required)
"""

from typing import Annotated, List, Optional
from fastapi import APIRouter, Depends, status

from app.database.models import ContentType
from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_content_service
from app.schemas.auth import User
from app.schemas.content import (
    ContentItemCreate,
    ContentItemResponse,
    ContentItemUpdate,
    ContentSummary,
)
from app.services.content_service import ContentService

router = APIRouter(
    prefix="/admin/content",
    tags=["Admin/Content"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)


@router.get("/summary", response_model=ContentSummary, status_code=status.HTTP_200_OK)
def get_content_summary(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ContentService, Depends(get_content_service)],
):
    """Total and published counts per content type"""
    return service.get_summary()


@router.get("", response_model=List[ContentItemResponse], status_code=status.HTTP_200_OK)
def list_content(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ContentService, Depends(get_content_service)],
    type: Optional[ContentType] = None,  # pylint: disable=redefined-builtin
):
    """List tips, FAQs and announcements, including unpublished drafts"""
    return service.list_items(type)


@router.post(
    "", response_model=ContentItemResponse, status_code=status.HTTP_201_CREATED
)
def create_content(
    data: ContentItemCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ContentService, Depends(get_content_service)],
):
    """Create a tip, FAQ or announcement"""
    return service.create_item(admin, data)


@router.put(
    "/{item_id}",
    response_model=ContentItemResponse,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Content not found"}},
)
def update_content(
    item_id: str,
    data: ContentItemUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ContentService, Depends(get_content_service)],
):
    """Edit an item, including publishing or unpublishing it"""
    return service.update_item(admin, item_id, data)


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Content not found"}},
)
def delete_content(
    item_id: str,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ContentService, Depends(get_content_service)],
):
    """Permanently delete an item"""
    service.delete_item(admin, item_id)
    return {"message": "Content deleted successfully"}
