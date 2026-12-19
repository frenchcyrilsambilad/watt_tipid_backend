"""
Database models representing BSON structures stored in MongoDB.
"""

from datetime import datetime, timezone
from typing import List, Optional
from enum import Enum
from pydantic import BaseModel, Field
from app.core.config import DEFAULT_RATE
from app.schemas.household import HouseholdProfile
from app.schemas.reference_source import ReferenceSource
from app.schemas.recommendation_basis import RecommendationBasis

CREATED_AT_DESC = "UTC creation time"
USER_ID_DESC = "Owner's user UUIDv4 string"


class UserRole(str, Enum):
    """Enum representing the access role of a user account."""

    USER = "user"
    ADMIN = "admin"


class ApplianceAnalysisStatus(str, Enum):
    """Enum representing the analysis status of an appliance."""

    NOT_ANALYZED = "NOT_ANALYZED"
    EFFICIENT = "EFFICIENT"
    HAS_RECOMMENDATIONS = "HAS_RECOMMENDATIONS"


class AnalysisSessionStatus(str, Enum):
    """Enum representing the status of a saving tip analysis session."""

    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    OUTDATED = "OUTDATED"


class TipType(str, Enum):
    """Enum representing the type of saving tip."""

    CALCULATED = "CALCULATED"
    REFERENCE = "REFERENCE"


class TipStatus(str, Enum):
    """Enum representing the lifecycle status of a saving tip."""

    ACTIVE = "active"
    COMPLETED = "completed"
    OUTDATED = "outdated"
    STALE = "stale"
    DELETED = "deleted"


class PriorityLevel(str, Enum):
    """Enum representing the priority level of a saving tip."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class EffortLevel(str, Enum):
    """Enum representing the effort level required for a saving tip."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class UserSettings(BaseModel):
    """Pydantic representation of user settings nested inside UserInDB"""

    electricity_rate_php_kwh: float = Field(
        default=DEFAULT_RATE, description="Electricity rate in PHP/kWh"
    )


class UserInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the users collection"""

    id: str = Field(..., description="Unique user UUIDv4 string")
    email: str = Field(..., description="User email address")
    password: Optional[str] = Field(
        default=None,
        description="Hashed password string or None for Google-only accounts",
    )
    first_name: str = Field(..., description="First name")
    last_name: str = Field(..., description="Last name")
    is_active: bool = Field(
        default=True, description="Whether the user account is active"
    )
    role: UserRole = Field(
        default=UserRole.USER,
        description="Access role; documents without a role are household users",
    )
    barangay_city: str = Field(default="", description="User's location")
    household_profile: Optional[HouseholdProfile] = Field(
        default=None, description="Household details owned by this user account"
    )
    google_id: Optional[str] = Field(default=None, description="Google OAuth sub ID")
    email_verified_at: Optional[datetime] = Field(
        default=None, description="UTC email verification time"
    )
    session_version: int = 0
    settings: UserSettings = Field(
        default_factory=UserSettings,
        description="User configuration settings",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )


class RefreshTokenInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the refresh_tokens collection"""

    id: str = Field(..., description="Unique refresh token record UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    token_hash: str = Field(..., description="SHA-256 hash of the raw refresh token")
    expires_at: datetime = Field(..., description="UTC expiration time")
    revoked: bool = Field(default=False, description="Whether this token was revoked")
    session_version: int = 0
    created_at: datetime = Field(..., description=CREATED_AT_DESC)


class ApplianceInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the appliances collection"""

    id: str = Field(..., description="Unique appliance UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    name: str = Field(..., description="Appliance name")
    category: str = Field(..., description="Appliance category")
    wattage_watts: float = Field(..., description="Wattage rating")
    daily_usage_hours: float = Field(..., description="Daily run hours")
    quantity: int = Field(
        default=1, gt=0, strict=True,
        description="Number of identical units; missing legacy values mean one unit",
    )
    duty_cycle_percent: int = Field(
        default=100, ge=1, le=100,
        description="Share of on-hours drawing rated watts (compressor cycling); missing legacy values mean 100",
    )
    days_per_week: int = Field(
        default=7, ge=1, le=7,
        description="Days per week the appliance is used; missing legacy values mean every day",
    )
    icon: Optional[str] = Field(
        default="plug",
        deprecated=True,
        description="[DEPRECATED] Legacy icon identifier string",
    )
    is_active: bool = Field(
        default=True, description="Whether this appliance is active"
    )
    analysis_status: ApplianceAnalysisStatus = Field(
        default=ApplianceAnalysisStatus.NOT_ANALYZED,
        description="Persisted analysis status for the appliance",
    )
    analysis_session_id: Optional[str] = Field(
        default=None,
        description="UUID of the analysis session that set the status",
    )
    created_at: datetime = Field(..., description=CREATED_AT_DESC)
    updated_at: datetime = Field(..., description="UTC update time")


class MonthlyEnergyInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the monthly_energy collection"""

    id: Optional[str] = Field(None, description="Optional snapshot UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    month: str = Field(..., description="YYYY-MM format representation of the month")
    kwh: float = Field(..., description="Total monthly consumption in kWh")
    cost_php: float = Field(..., description="Total projected cost in PHP")
    rate_php_kwh: Optional[float] = Field(
        None, description="Electricity rate in PHP/kWh"
    )
    created_at: Optional[datetime] = Field(None, description=CREATED_AT_DESC)
    source_bill_id: Optional[str] = None
    is_bill_linked: bool = False


class SavingTipSessionInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the saving_tip_sessions collection"""

    id: str = Field(..., description="Unique session UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    household_snapshot_version: str = Field(
        ..., description="Deterministic serialized version of household energy state"
    )
    active_appliance_count: int = Field(
        ..., description="Number of active appliances evaluated in this session"
    )
    basis: RecommendationBasis | None = None
    review_reasons: List[str] = Field(default_factory=list)
    status: AnalysisSessionStatus = Field(
        ..., description="Session status: IN_PROGRESS, COMPLETED, FAILED, OUTDATED"
    )
    started_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC time analysis started",
    )
    completed_at: Optional[datetime] = Field(
        default=None, description="UTC time analysis completed"
    )
    next_allowed_analysis_at: Optional[datetime] = Field(
        default=None,
        description="UTC timestamp after which next analysis is allowed (24h cooldown)",
    )
    error_message: Optional[str] = Field(
        default=None, description="Error message if analysis failed or was invalidated"
    )
    tips_count: int = Field(
        default=0, description="Total tips generated during session"
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC update time",
    )


class SavingTipInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the saving_tips collection"""

    id: str = Field(..., description="Unique saving tip UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    session_id: Optional[str] = Field(
        default=None, description="Parent analysis session UUIDv4 string"
    )
    basis: RecommendationBasis | None = None
    dedup_key: str | None = None
    review_reasons: List[str] = Field(default_factory=list)
    appliance_id: str = Field(..., description="Target appliance UUIDv4 string")
    appliance_name: str = Field(..., description="Snapshot of appliance name")
    appliance_category: str = Field(..., description="Snapshot of appliance category")
    appliance_wattage_watts: float = Field(
        ..., description="Snapshot of appliance wattage in watts"
    )
    appliance_daily_usage_hours: float = Field(
        ..., description="Snapshot of appliance daily usage in hours"
    )
    appliance_quantity: int = Field(
        default=1, gt=0, strict=True, description="Snapshot of identical appliance units"
    )
    appliance_monthly_kwh: float = Field(
        ..., description="Snapshot of appliance projected monthly kWh"
    )
    title: str = Field(..., description="Saving tip title")
    description: str = Field(..., description="Detailed saving recommendation")
    priority: PriorityLevel = Field(
        ..., description="Priority level: LOW, MEDIUM, HIGH"
    )
    effort_level: EffortLevel = Field(
        ..., description="Effort required: LOW, MEDIUM, HIGH"
    )
    recommended_daily_usage_reduction_hours: Optional[float] = Field(
        default=None, description="Recommended daily reduction in hours"
    )
    estimated_monthly_savings: Optional[float] = Field(
        default=None, description="Calculated monthly savings in PHP"
    )
    tip_type: TipType = Field(..., description="Tip type: CALCULATED or REFERENCE")
    source_url: Optional[str] = Field(
        default=None, description="External reference URL"
    )
    source_name: Optional[str] = Field(
        default=None, description="External reference source name"
    )
    status: TipStatus = Field(
        default=TipStatus.ACTIVE,
        description="Lifecycle status: active, completed, stale, deleted",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC time recommendation was generated by AI",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC update time",
    )


class ContentType(str, Enum):
    """Enum representing the kind of admin-managed content."""

    TIP = "tip"
    FAQ = "faq"
    ANNOUNCEMENT = "announcement"


class AnnouncementTone(str, Enum):
    """Enum representing how prominently an announcement banner is styled."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"


class ContentItemInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the content_items collection"""

    id: str = Field(..., description="Unique content item UUIDv4 string")
    type: ContentType = Field(..., description="tip, faq or announcement")
    title: str = Field(..., description="Tip title, FAQ question or announcement title")
    body: str = Field(..., description="Tip text, FAQ answer or announcement message")
    category: Optional[str] = Field(
        default=None, description="Appliance category a tip relates to (tips only)"
    )
    tone: Optional[AnnouncementTone] = Field(
        default=None, description="Banner style (announcements only)"
    )
    is_published: bool = Field(
        default=False, description="Whether households can see this item"
    )
    sort_order: int = Field(default=0, description="Lower numbers are shown first")
    starts_at: Optional[datetime] = Field(
        default=None, description="UTC time an announcement starts showing"
    )
    ends_at: Optional[datetime] = Field(
        default=None, description="UTC time an announcement stops showing"
    )
    created_by: str = Field(..., description="Admin user UUIDv4 string")
    updated_by: str = Field(..., description="Admin user UUIDv4 string")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC update time",
    )


class AppliancePresetInDB(ReferenceSource):
    """Pydantic model representing a MongoDB document in the appliance_presets collection"""

    id: str = Field(..., description="Unique preset UUIDv4 string")
    name: str = Field(..., description="Common appliance name, e.g. Inverter aircon 1HP")
    category: str = Field(..., description="Appliance category")
    wattage_watts: float = Field(..., description="Typical power rating in watts")
    daily_usage_hours: float = Field(..., description="Typical run hours per day")
    is_active: bool = Field(
        default=True, description="Whether households can pick this preset"
    )
    created_by: str = Field(..., description="Admin user UUIDv4 string")
    updated_by: str = Field(..., description="Admin user UUIDv4 string")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC update time",
    )


class ElectricityRateInDB(ReferenceSource):
    """Pydantic model representing a MongoDB document in the electricity_rates collection.

    A rate applies from effective_from until the provider's next rate starts.
    Records are kept as history once they take effect.
    """

    id: str = Field(..., description="Unique rate record UUIDv4 string")
    provider: str = Field(..., description="Distribution utility, e.g. VECO")
    rate_php_per_kwh: float = Field(..., description="Rate in PHP per kWh")
    unit: str = Field(default="PHP/kWh", description="Unit of the rate")
    effective_from: str = Field(..., description="First day the rate applies (YYYY-MM-DD)")
    notes: str = Field(default="", description="Source or remarks, e.g. VECO advisory")
    created_by: str = Field(..., description="Admin user UUIDv4 string")
    updated_by: str = Field(..., description="Admin user UUIDv4 string")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC update time",
    )


class SystemSettingsInDB(BaseModel):
    """The single settings document in the system_settings collection (id "global")"""

    id: str = Field(default="global", description="Always 'global'")
    registration_open: bool = Field(default=True, description="Whether new households can sign up")
    ai_features_enabled: bool = Field(default=True, description="Whether AI chat and AI saving tips run")
    maintenance_mode: bool = Field(default=False, description="Whether households see a maintenance notice")
    maintenance_message: str = Field(
        default="WattTipid is being updated. Please check back soon.",
        description="Shown to households during maintenance",
    )
    login_lockout_enabled: bool = Field(default=True, description="Lock sign-in after repeated failures")
    login_max_attempts: int = Field(default=5, description="Failed sign-ins before the lock")
    login_lockout_minutes: int = Field(default=15, description="How long the lock lasts")
    sessions_revoked_before: Optional[datetime] = Field(
        default=None, description="Access tokens issued before this UTC time are rejected"
    )
    updated_by: Optional[str] = Field(default=None, description="Admin user UUIDv4 string")
    updated_at: Optional[datetime] = Field(default=None, description="UTC update time")


class AuditCategory(str, Enum):
    """Enum representing the area of an audit log entry."""

    ACCOUNTS = "accounts"
    CONTENT = "content"
    REFERENCE = "reference"
    HOUSEHOLD_DATA = "household_data"
    SETTINGS = "settings"
    SECURITY = "security"
    BACKUP = "backup"
    SUPPORT = "support"


class AuditLogInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the audit_logs collection.

    Summaries are written by the app and never contain passwords, tokens or keys.
    """

    id: str = Field(..., description="Unique log entry UUIDv4 string")
    category: AuditCategory = Field(..., description="Area of the action")
    action: str = Field(..., description="Machine-readable action, e.g. user.suspend")
    summary: str = Field(..., description="Human-readable description")
    actor_id: Optional[str] = Field(default=None, description="Admin who acted; null for system events")
    actor_email: Optional[str] = Field(default=None, description="Admin email at the time")
    target_id: Optional[str] = Field(default=None, description="Affected record id")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description=CREATED_AT_DESC,
    )


class TicketKind(str, Enum):
    """Enum representing what a household sent."""

    FEEDBACK = "feedback"
    INQUIRY = "inquiry"


class TicketTopic(str, Enum):
    """Enum representing what a support ticket is about."""

    ACCOUNT = "account"
    ESTIMATES = "estimates"
    APPLIANCES = "appliances"
    AI = "ai"
    TECHNICAL = "technical"
    OTHER = "other"


class TicketStatus(str, Enum):
    """Enum representing where a support ticket is in its lifecycle."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketReply(BaseModel):
    """An administrator reply stored inside its ticket"""

    id: str = Field(..., description="Unique reply UUIDv4 string")
    author_id: str = Field(..., description="Admin user UUIDv4 string")
    author_name: str = Field(..., description="Admin first name shown to the household")
    body: str = Field(..., description="Reply text")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description=CREATED_AT_DESC
    )


class TicketEvent(BaseModel):
    """A status change stored inside its ticket (the ticket's history)"""

    from_status: Optional[TicketStatus] = Field(default=None, description="Null when created")
    to_status: TicketStatus = Field(..., description="New status")
    actor_id: str = Field(..., description="Who changed it")
    actor_label: str = Field(..., description="Household or admin email at the time")
    at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description="UTC time of change"
    )


class SupportTicketInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the support_tickets collection.

    Replies and status history live inside the ticket, so they always stay
    linked to the household's original feedback or inquiry.
    """

    id: str = Field(..., description="Unique ticket UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    user_email: str = Field(..., description="Household email when the ticket was sent")
    user_name: str = Field(..., description="Household name when the ticket was sent")
    kind: TicketKind = Field(..., description="feedback or inquiry")
    topic: TicketTopic = Field(..., description="What it is about")
    subject: str = Field(..., description="Inquiry subject, or a short label for feedback")
    message: str = Field(..., description="The household's message")
    rating: Optional[int] = Field(default=None, description="1-5 stars (feedback only)")
    status: TicketStatus = Field(default=TicketStatus.OPEN, description="Lifecycle state")
    replies: List[TicketReply] = Field(default_factory=list, description="Admin replies, oldest first")
    history: List[TicketEvent] = Field(default_factory=list, description="Status changes, oldest first")
    has_unread_reply: bool = Field(
        default=False, description="True until the household opens a new reply"
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description=CREATED_AT_DESC
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description="UTC update time"
    )


class BillSource(str, Enum):
    """Enum representing how a bill's details were entered."""

    SCANNED = "scanned"
    MANUAL = "manual"


class BillInDB(BaseModel):
    """Pydantic model representing a MongoDB document in the bills collection.

    Only the reviewed bill details are stored. The uploaded photo or PDF is read
    in memory and never saved, because bills carry names, addresses and account numbers.
    """

    id: str = Field(..., description="Unique bill UUIDv4 string")
    user_id: str = Field(..., description=USER_ID_DESC)
    provider: str = Field(..., description="Distribution utility, e.g. Visayan Electric (VECO)")
    billing_period_start: str = Field(..., description="First day of the billing period (YYYY-MM-DD)")
    billing_period_end: str = Field(..., description="Last day of the billing period (YYYY-MM-DD)")
    billing_month: str = Field(..., description="YYYY-MM of the period end; one bill per month")
    kwh: float = Field(..., description="Total kWh used in the period")
    amount_due_php: float = Field(..., description="Total amount due in PHP")
    due_date: str = Field(..., description="Payment due date (YYYY-MM-DD)")
    billing_days: Optional[int] = Field(None, ge=1, le=63, description="Reviewed day count printed on the bill")
    source: BillSource = Field(..., description="scanned (AI-read) or manual")
    edited_fields: List[str] = Field(
        default_factory=list, description="Fields the household corrected after scanning"
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description=CREATED_AT_DESC
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), description="UTC update time"
    )
