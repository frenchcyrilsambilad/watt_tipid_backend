"""
Admin user management schemas
"""

import re
from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, EmailStr, Field, ValidationInfo, field_validator
from app.database.models import UserRole

SPECIAL_CHARACTERS = r"[ !\"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~]"


class AdminUserCreate(BaseModel):
    """Admin request to create a user account"""

    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    barangay_city: str = Field(default="", max_length=200)
    role: UserRole = UserRole.USER

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        """Apply the same password rules as household registration"""
        if not re.search(r"[A-Z]", value):
            raise ValueError("Password must contain at least one uppercase letter.")
        if not re.search(r"[a-z]", value):
            raise ValueError("Password must contain at least one lowercase letter.")
        if not re.search(r"\d", value):
            raise ValueError("Password must contain at least one number.")
        if not re.search(SPECIAL_CHARACTERS, value):
            raise ValueError("Password must contain at least one special character.")
        return value

    @field_validator("first_name", "last_name", "barangay_city")
    @classmethod
    def strip_text(cls, value: str, info: ValidationInfo) -> str:
        """Trim surrounding whitespace from text fields"""
        value = value.strip()
        if info.field_name in ("first_name", "last_name") and not value:
            raise ValueError("Name can't be blank")
        return value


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
