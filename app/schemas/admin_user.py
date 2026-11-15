"""
Admin user management schemas
"""

from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, EmailStr, Field, ValidationInfo, field_validator
from app.database.models import UserRole

class AdminUserUpdate(BaseModel):
    """Admin request to edit a user account; omitted fields stay unchanged"""

    email: Optional[EmailStr] = None
    first_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    barangay_city: Optional[str] = Field(default=None, max_length=200)
    role: Optional[UserRole] = None

    @field_validator("first_name", "last_name", "barangay_city")
    @classmethod
    def strip_text(cls, value: Optional[str], info: ValidationInfo) -> Optional[str]:
        """Trim surrounding whitespace from text fields"""
        if value is None:
            return None
        value = value.strip()
        if info.field_name in ("first_name", "last_name") and not value:
            raise ValueError("Name can't be blank")
        return value


class AdminUserStatusUpdate(BaseModel):
    """Admin request to suspend or reactivate an account"""

    is_active: bool


class AdminUserResponse(BaseModel):
    """User account as shown to admins (never includes credentials)"""

    id: str
    email: str
    first_name: str
    last_name: str
    barangay_city: str
    role: UserRole
    is_active: bool
    sign_in_methods: List[Literal["password", "google"]]
    email_verified_at: Optional[datetime] = None
    created_at: datetime


class AdminUserListResponse(BaseModel):
    """Paginated admin user list"""

    items: List[AdminUserResponse]
    total: int
    page: int
    page_size: int


class AdminUserSummary(BaseModel):
    """Account counts for the admin dashboard"""

    total_users: int
    active_users: int
    suspended_users: int
    admins: int
    new_last_7_days: int
