"""
Admin-managed content schemas (energy-saving tips, FAQs and announcements)
"""

from datetime import datetime, timezone
from typing import Dict, Optional
from pydantic import BaseModel, Field, field_validator, model_validator
from app.database.models import AnnouncementTone, ContentType

# Maximum lengths per content type: (title, body)
LENGTH_LIMITS: Dict[ContentType, tuple[int, int]] = {
    ContentType.TIP: (120, 1000),
    ContentType.FAQ: (200, 2000),
    ContentType.ANNOUNCEMENT: (120, 500),
}
TITLE_LABELS = {
    ContentType.TIP: "Title",
    ContentType.FAQ: "Question",
    ContentType.ANNOUNCEMENT: "Title",
}
BODY_LABELS = {
    ContentType.TIP: "Tip",
    ContentType.FAQ: "Answer",
    ContentType.ANNOUNCEMENT: "Message",
}


def _utc_timestamp(value: Optional[datetime]) -> Optional[datetime]:
    """MongoDB's naive timestamps represent UTC; compare schedules consistently."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class ContentItemCreate(BaseModel):
    """Admin request to create a content item"""

    type: ContentType
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    category: Optional[str] = Field(default=None, max_length=50)
    tone: Optional[AnnouncementTone] = None
    is_published: bool = False
    sort_order: int = Field(default=0, ge=0, le=9999)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None

    _normalize_times = field_validator("starts_at", "ends_at")(_utc_timestamp)

    @field_validator("title", "body")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        """Trim whitespace and reject blank text"""
        value = value.strip()
        if not value:
            raise ValueError("This field can't be blank")
        return value

    @field_validator("category")
    @classmethod
    def strip_category(cls, value: Optional[str]) -> Optional[str]:
        """Treat a blank category as no category"""
        if value is None:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def apply_type_rules(self) -> "ContentItemCreate":
        """Enforce per-type lengths and drop fields that don't apply to the type"""
        title_max, body_max = LENGTH_LIMITS[self.type]
        if len(self.title) > title_max:
            raise ValueError(
                f"{TITLE_LABELS[self.type]} must be {title_max} characters or fewer"
            )
        if len(self.body) > body_max:
            raise ValueError(
                f"{BODY_LABELS[self.type]} must be {body_max} characters or fewer"
            )

        if self.type == ContentType.ANNOUNCEMENT:
            self.tone = self.tone or AnnouncementTone.INFO
            if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
                raise ValueError("The end time must be after the start time")
        else:
            self.tone = None
            self.starts_at = None
            self.ends_at = None

        if self.type != ContentType.TIP:
            self.category = None
        return self


class ContentItemUpdate(BaseModel):
    """Admin request to edit a content item; omitted fields stay unchanged.

    The type can't change. Send null for starts_at, ends_at or category to clear them.
    """

    title: Optional[str] = None
    body: Optional[str] = None
    category: Optional[str] = None
    tone: Optional[AnnouncementTone] = None
    is_published: Optional[bool] = None
    sort_order: Optional[int] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None

    _normalize_times = field_validator("starts_at", "ends_at")(_utc_timestamp)


class ContentItemResponse(BaseModel):
    """Content item as shown to admins"""

    id: str
    type: ContentType
    title: str
    body: str
    category: Optional[str] = None
    tone: Optional[AnnouncementTone] = None
    is_published: bool
    sort_order: int
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PublicContentItem(BaseModel):
    """Published content item as shown to households and visitors"""

    id: str
    type: ContentType
    title: str
    body: str
    category: Optional[str] = None
    tone: Optional[AnnouncementTone] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    updated_at: datetime


class ContentTypeCount(BaseModel):
    """Total and published counts for one content type"""

    total: int
    published: int


class ContentSummary(BaseModel):
    """Content counts for the admin dashboard"""

    tip: ContentTypeCount
    faq: ContentTypeCount
    announcement: ContentTypeCount
