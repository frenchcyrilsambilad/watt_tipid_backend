"""
Authentication schemas
"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field, field_validator
from app.database.models import UserRole
from app.schemas.user_settings import NewPasswordFields


class RegisterRequest(BaseModel):
    """Register request schema"""

    email: EmailStr
    password: str
    first_name: str
    last_name: str
    barangay_city: str


class RegisterResponse(BaseModel):
    """Register response schema"""

    message: str


class LoginRequest(BaseModel):
    """Login request schema"""

    email: EmailStr
    password: str


class UserResponse(BaseModel):
    """User response schema"""

    id: str
    email: EmailStr
    first_name: str
    last_name: str
    barangay_city: str
    role: UserRole = UserRole.USER
    created_at: datetime


class User(BaseModel):
    """User model schema"""

    id: str
    email: str
    password: Optional[str] = None # Google Auth doesn't need a password
    first_name: str
    last_name: str
    is_active: bool
    role: UserRole = UserRole.USER
    barangay_city: str
    created_at: datetime


class GoogleLoginRequest(BaseModel):
    """Google OAuth credential login request schema"""

    credential: str


class RegisterVerifyRequest(BaseModel):
    """Registration verification request schema"""

    email: EmailStr
    code: str


class RegisterResendRequest(BaseModel):
    """Registration code resend request schema"""

    email: EmailStr


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmRequest(NewPasswordFields):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")

    @field_validator("new_password")
    @classmethod
    def within_bcrypt_limit(cls, password: str) -> str:
        if len(password.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return password


class PasswordResetResponse(BaseModel):
    message: str
