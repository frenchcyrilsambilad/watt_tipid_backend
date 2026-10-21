"""
Published content endpoints (public: used by the landing page and household app)
"""

from typing import Annotated, List
from fastapi import APIRouter, Depends, status

from app.database.models import ContentType
from app.dependencies.services import get_content_service
from app.schemas.content import PublicContentItem
from app.services.content_service import ContentService

router = APIRouter(prefix="/content", tags=["Content"])


@router.get(
    "/{content_type}",
    response_model=List[PublicContentItem],
    status_code=status.HTTP_200_OK,
)
def list_published_content(
    content_type: ContentType,
    service: Annotated[ContentService, Depends(get_content_service)],
):
    """Published tips, FAQs or currently active announcements"""
    return service.list_published(content_type)
