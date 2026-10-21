"""
System settings, status, audit log and backup schemas
"""

from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.database.models import AuditCategory


class SystemSettingsResponse(BaseModel):
    """Settings admins can change"""

    registration_open: bool
    ai_features_enabled: bool
    maintenance_mode: bool
    maintenance_message: str
    login_lockout_enabled: bool
    login_max_attempts: int
    login_lockout_minutes: int
    sessions_revoked_before: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class SystemSettingsUpdate(BaseModel):
    """Admin change to settings. Only these fields exist; anything else is rejected."""

    model_config = ConfigDict(extra="forbid")

    registration_open: Optional[bool] = None
    ai_features_enabled: Optional[bool] = None
    maintenance_mode: Optional[bool] = None
    maintenance_message: Optional[str] = Field(default=None, min_length=1, max_length=300)
    login_lockout_enabled: Optional[bool] = None
    login_max_attempts: Optional[int] = Field(default=None, ge=3, le=20)
    login_lockout_minutes: Optional[int] = Field(default=None, ge=1, le=1440)

    @field_validator("maintenance_message")
    @classmethod
    def strip_message(cls, value: Optional[str]) -> Optional[str]:
        """Trim and reject a blank message"""
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("The maintenance message can't be blank")
        return value


class PublicSystemStatus(BaseModel):
    """What the household app needs to know before showing pages"""

    maintenance_mode: bool
    maintenance_message: str
    registration_open: bool
    ai_features_enabled: bool


class ServiceStatus(BaseModel):
    """Whether a backing service answered and how fast"""

    name: str
    reachable: bool
    latency_ms: Optional[int] = None
    detail: str


class IntegrationStatus(BaseModel):
    """An external integration, with any secret masked"""

    name: str
    configured: bool
    detail: str


class CollectionCount(BaseModel):
    """Number of documents in a collection"""

    name: str
    documents: int


class BackupStatus(BaseModel):
    """The most recently recorded backup"""

    last_backup_on: Optional[date] = None
    recorded_by: Optional[str] = None
    recorded_at: Optional[datetime] = None
    note: Optional[str] = None


class SystemOverview(BaseModel):
    """Environment, health, integrations and backup status (no secrets)"""

    environment: str
    version: str
    services: List[ServiceStatus]
    integrations: List[IntegrationStatus]
    collections: List[CollectionCount]
    backup: BackupStatus


class AuditLogResponse(BaseModel):
    """One audit log entry"""

    id: str
    category: AuditCategory
    action: str
    summary: str
    actor_email: Optional[str] = None
    target_id: Optional[str] = None
    created_at: datetime


class AuditLogList(BaseModel):
    """Paginated audit log"""

    items: List[AuditLogResponse]
    total: int
    page: int
    page_size: int


class BackupRecordCreate(BaseModel):
    """Admin record that a database backup was taken"""

    backed_up_on: date
    note: str = Field(..., min_length=1, max_length=300)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str) -> str:
        """Trim and reject a blank note"""
        value = value.strip()
        if not value:
            raise ValueError("Describe the backup, e.g. where the file is stored")
        return value


class SignOutEveryoneResult(BaseModel):
    """Outcome of signing everyone out"""

    sessions_revoked: int
    revoked_before: datetime


AuditCategoryFilter = Literal[
    "accounts", "content", "reference", "household_data", "settings", "security", "backup"
]
