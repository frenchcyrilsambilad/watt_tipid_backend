"""
Admin-managed content business logic (energy-saving tips, FAQs and announcements)
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import HTTPException, status
from pydantic import ValidationError

from app.database.models import AuditCategory, ContentItemInDB, ContentType
from app.repositories.audit_log import AuditLogRepository
from app.repositories.content_item import ContentItemRepository
from app.schemas.auth import User
from app.schemas.content import (
    ContentItemCreate,
    ContentItemResponse,
    ContentItemUpdate,
    ContentSummary,
    PublicContentItem,
)

logger = logging.getLogger(__name__)

PUBLIC_LIMIT = 50
EDITABLE_FIELDS = (
    "title",
    "body",
    "category",
    "tone",
    "is_published",
    "sort_order",
    "starts_at",
    "ends_at",
)


class ContentService:
    """Coordinates admin content editing and published content for households"""

    def __init__(self, content_repo: ContentItemRepository, audit_repo: AuditLogRepository):
        self.content_repo = content_repo
        self.audit = audit_repo

    @staticmethod
    def _to_response(item: ContentItemInDB) -> ContentItemResponse:
        return ContentItemResponse(**item.model_dump())

    def _get_or_404(self, item_id: str) -> ContentItemInDB:
        item = self.content_repo.get_by_id(item_id)
        if not item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Content not found",
            )
        return item

    def list_published(self, content_type: ContentType) -> List[PublicContentItem]:
        """Published items households can see right now"""
        items = self.content_repo.list_published(
            content_type, datetime.now(timezone.utc), PUBLIC_LIMIT
        )
        return [PublicContentItem(**item.model_dump()) for item in items]

    def list_items(self, content_type: Optional[ContentType]) -> List[ContentItemResponse]:
        """All items for admins, including drafts"""
        return [self._to_response(i) for i in self.content_repo.list_items(content_type)]

    def get_summary(self) -> ContentSummary:
        """Total and published counts per type"""
        return ContentSummary.model_validate(self.content_repo.count_by_type())

    def create_item(self, admin: User, data: ContentItemCreate) -> ContentItemResponse:
        """Create a tip, FAQ or announcement"""
        item = ContentItemInDB(
            id=str(uuid.uuid4()),
            created_by=admin.id,
            updated_by=admin.id,
            **data.model_dump(),
        )
        self.content_repo.create(item)
        logger.info("Admin %s created %s %s", admin.id, item.type.value, item.id)
        self.audit.record(
            admin, AuditCategory.CONTENT, f"{item.type.value}.create",
            f"Added {item.type.value} \"{item.title}\""
            f"{' (published)' if item.is_published else ' (draft)'}", item.id,
        )
        return self._to_response(item)

    def update_item(
        self, admin: User, item_id: str, data: ContentItemUpdate
    ) -> ContentItemResponse:
        """Edit an item; the merged result must still pass the create rules"""
        item = self._get_or_404(item_id)
        merged = {field: getattr(item, field) for field in EDITABLE_FIELDS}
        merged.update(data.model_dump(exclude_unset=True))

        try:
            validated = ContentItemCreate(type=item.type, **merged)
        except ValidationError as exc:
            message = exc.errors()[0]["msg"].removeprefix("Value error, ")
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=message,
            ) from exc

        changes = validated.model_dump(include=set(EDITABLE_FIELDS))
        changes["updated_by"] = admin.id
        changes["updated_at"] = datetime.now(timezone.utc)
        self.content_repo.update(item_id, changes)
        logger.info("Admin %s updated %s %s", admin.id, item.type.value, item_id)
        if validated.is_published != item.is_published:
            what = "Published" if validated.is_published else "Unpublished"
        else:
            what = "Edited"
        self.audit.record(
            admin, AuditCategory.CONTENT, f"{item.type.value}.update",
            f"{what} {item.type.value} \"{validated.title}\"", item_id,
        )
        return self._to_response(self._get_or_404(item_id))

    def delete_item(self, admin: User, item_id: str) -> None:
        """Permanently delete an item"""
        item = self._get_or_404(item_id)
        self.content_repo.delete(item_id)
        logger.info("Admin %s deleted %s %s", admin.id, item.type.value, item_id)
        self.audit.record(
            admin, AuditCategory.CONTENT, f"{item.type.value}.delete",
            f"Deleted {item.type.value} \"{item.title}\"", item_id,
        )
