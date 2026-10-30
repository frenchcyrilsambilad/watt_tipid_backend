"""
System settings, security controls, system status and audit log
"""

import logging
import os
import time
from datetime import date, datetime, timezone
from typing import Any, Callable, List, Optional
from urllib.parse import urlparse

from fastapi import HTTPException, status
from pydantic import ValidationError

from app.core import config
from app.database.models import AuditCategory, SystemSettingsInDB
from app.database.mongodb import client as mongo_client, database
from app.database.redis import redis_client
from app.repositories.audit_log import AuditLogRepository
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.system_settings import SystemSettingsRepository
from app.schemas.auth import User
from app.utils.ph_time import today_in_ph
from app.schemas.system import (
    AuditLogList,
    AuditLogResponse,
    BackupRecordCreate,
    BackupStatus,
    CollectionCount,
    IntegrationStatus,
    PublicSystemStatus,
    ServiceStatus,
    SignOutEveryoneResult,
    SystemOverview,
    SystemSettingsResponse,
    SystemSettingsUpdate,
)

logger = logging.getLogger(__name__)

SETTINGS_CACHE_KEY = "system:settings"
SETTINGS_CACHE_SECONDS = 60
REPORTED_COLLECTIONS = (
    "users",
    "appliances",
    "monthly_energy",
    "saving_tips",
    "saving_tip_sessions",
    "content_items",
    "appliance_presets",
    "electricity_rates",
    "audit_logs",
    "subscription_plans",
    "subscription_accounts",
)

# How each setting change reads in the audit log
CHANGE_SUMMARIES: dict[str, Callable[[Any], str]] = {
    "registration_open": lambda v: "Opened new sign-ups" if v else "Closed new sign-ups",
    "ai_features_enabled": lambda v: "Turned on AI features" if v else "Turned off AI features",
    "maintenance_mode": lambda v: "Turned on maintenance mode" if v else "Turned off maintenance mode",
    "maintenance_message": lambda _: "Changed the maintenance message",
    "login_lockout_enabled": lambda v: "Turned on sign-in lockout" if v else "Turned off sign-in lockout",
    "login_max_attempts": lambda v: f"Set sign-in lockout to {v} failed attempts",
    "login_lockout_minutes": lambda v: f"Set sign-in lockout duration to {v} minutes",
}


def mask_secret(value: str) -> str:
    """Show only the last four characters of a secret"""
    return f"ending ••••{value[-4:]}" if len(value) >= 8 else "set (hidden)"


def mask_email(value: str) -> str:
    """j•••@gmail.com style masking"""
    name, _, domain = value.partition("@")
    return f"{name[:1]}•••@{domain}" if domain else "set (hidden)"


def database_host(url: Optional[str]) -> str:
    """The database host without any username or password"""
    if not url:
        return "not configured"
    try:
        return urlparse(url).hostname or "unknown host"
    except ValueError:
        return "unknown host"


async def load_settings(repo: SystemSettingsRepository) -> SystemSettingsInDB:
    """Current settings, cached briefly in Redis so every request doesn't hit MongoDB"""
    try:
        cached = await redis_client.get(SETTINGS_CACHE_KEY)
        if isinstance(cached, (str, bytes)):
            return SystemSettingsInDB.model_validate_json(cached)
    except (ValidationError, ValueError, TypeError):
        pass  # Fall back to the database
    except Exception:  # pylint: disable=broad-except
        logger.warning("Could not read cached system settings", exc_info=True)

    settings = repo.get()
    try:
        await redis_client.set(
            SETTINGS_CACHE_KEY, settings.model_dump_json(), ex=SETTINGS_CACHE_SECONDS
        )
    except Exception:  # pylint: disable=broad-except
        logger.warning("Could not cache system settings", exc_info=True)
    return settings


class SystemSettingsService:
    """Coordinates settings changes, security controls, status and the audit log"""

    def __init__(
        self,
        settings_repo: SystemSettingsRepository,
        audit_repo: AuditLogRepository,
        token_repo: RefreshTokenRepository,
    ):
        self.settings_repo = settings_repo
        self.audit_repo = audit_repo
        self.token_repo = token_repo

    async def _invalidate_cache(self) -> None:
        await redis_client.delete(SETTINGS_CACHE_KEY)

    # --- Settings -------------------------------------------------------------

    async def get_settings(self) -> SystemSettingsResponse:
        """Settings for the admin page"""
        settings = await load_settings(self.settings_repo)
        return SystemSettingsResponse(**settings.model_dump())

    async def get_public_status(self) -> PublicSystemStatus:
        """Flags the household app needs"""
        settings = await load_settings(self.settings_repo)
        return PublicSystemStatus(**settings.model_dump())

    async def update_settings(
        self, admin: User, data: SystemSettingsUpdate
    ) -> SystemSettingsResponse:
        """Save changed settings and log each change"""
        current = self.settings_repo.get()
        changes = {
            key: value
            for key, value in data.model_dump(exclude_unset=True, exclude_none=True).items()
            if getattr(current, key) != value
        }
        if changes:
            self.settings_repo.update(
                {**changes, "updated_by": admin.id, "updated_at": datetime.now(timezone.utc)}
            )
            await self._invalidate_cache()
            category = (
                AuditCategory.SECURITY
                if any(key.startswith("login_") for key in changes)
                else AuditCategory.SETTINGS
            )
            for key, value in changes.items():
                self.audit_repo.record(
                    admin, category, f"settings.{key}", CHANGE_SUMMARIES[key](value)
                )
        return SystemSettingsResponse(**self.settings_repo.get().model_dump())

    # --- Feature switches -----------------------------------------------------

    async def ensure_registration_open(self) -> None:
        """Stop new sign-ups when an admin has closed them"""
        if not (await load_settings(self.settings_repo)).registration_open:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="New sign-ups are closed right now. Please try again later.",
            )

    async def ensure_ai_enabled(self) -> None:
        """Stop AI requests when an admin has turned AI features off"""
        if not (await load_settings(self.settings_repo)).ai_features_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI features are turned off for now. Please try again later.",
            )

    # --- Sign-in lockout ------------------------------------------------------

    @staticmethod
    def _failure_key(email: str) -> str:
        return f"login:failures:{email.strip().lower()}"

    async def check_login_allowed(self, email: str) -> None:
        """Refuse sign-in while an account is locked after repeated failures"""
        settings = await load_settings(self.settings_repo)
        if not settings.login_lockout_enabled:
            return
        key = self._failure_key(email)
        try:
            failures = int(await redis_client.get(key) or 0)
        except (TypeError, ValueError):
            failures = 0
        if failures >= settings.login_max_attempts:
            seconds = await redis_client.ttl(key)
            minutes = max(1, -(-int(seconds) // 60)) if isinstance(seconds, int) and seconds > 0 else settings.login_lockout_minutes
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed sign-in attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            )

    async def record_login_failure(self, email: str) -> None:
        """Count a failed sign-in; the count resets after the lockout period"""
        settings = await load_settings(self.settings_repo)
        if not settings.login_lockout_enabled:
            return
        key = self._failure_key(email)
        failures = await redis_client.incr(key)
        if failures == 1:
            await redis_client.expire(key, settings.login_lockout_minutes * 60)
        if failures == settings.login_max_attempts:
            self.audit_repo.record(
                None,
                AuditCategory.SECURITY,
                "login.locked",
                f"Sign-in locked for {settings.login_lockout_minutes} minutes after "
                f"{failures} failed attempts on {email.strip().lower()}",
            )

    async def clear_login_failures(self, email: str) -> None:
        """Reset the failure count after a successful sign-in"""
        await redis_client.delete(self._failure_key(email))

    # --- Sessions ---------------------------------------------------------------

    async def sign_out_everyone(self, admin: User) -> SignOutEveryoneResult:
        """End every session except the acting admin's, effective immediately"""
        revoked_before = datetime.now(timezone.utc).replace(microsecond=0)
        revoked = self.token_repo.revoke_all_except_user(admin.id)
        self.settings_repo.update(
            {"sessions_revoked_before": revoked_before, "updated_by": admin.id, "updated_at": revoked_before}
        )
        await self._invalidate_cache()
        self.audit_repo.record(
            admin,
            AuditCategory.SECURITY,
            "sessions.revoke_all",
            f"Signed everyone out ({revoked} active session{'' if revoked == 1 else 's'} ended)",
        )
        return SignOutEveryoneResult(sessions_revoked=revoked, revoked_before=revoked_before)

    # --- Status -----------------------------------------------------------------

    async def get_overview(self) -> SystemOverview:
        """Environment, service health, integrations and backup status, without secrets"""
        services: List[ServiceStatus] = []

        started = time.perf_counter()
        try:
            mongo_client.admin.command("ping")
            services.append(ServiceStatus(
                name="Database (MongoDB)",
                reachable=True,
                latency_ms=round((time.perf_counter() - started) * 1000),
                detail=f"{config.MONGODB_DATABASE or 'default'} on {database_host(config.MONGODB_URL)}",
            ))
        except Exception:  # pylint: disable=broad-except
            services.append(ServiceStatus(
                name="Database (MongoDB)", reachable=False,
                detail=f"No answer from {database_host(config.MONGODB_URL)}",
            ))

        started = time.perf_counter()
        try:
            await redis_client.ping()
            services.append(ServiceStatus(
                name="Cache (Redis)", reachable=True,
                latency_ms=round((time.perf_counter() - started) * 1000),
                detail=f"Host {database_host(config.REDIS_URL)}",
            ))
        except Exception:  # pylint: disable=broad-except
            services.append(ServiceStatus(
                name="Cache (Redis)", reachable=False,
                detail=f"No answer from {database_host(config.REDIS_URL)}",
            ))

        integrations = [
            IntegrationStatus(
                name="Gemini AI",
                configured=bool(config.GEMINI_API_KEY),
                detail=(
                    f"Key {mask_secret(config.GEMINI_API_KEY)}, model {config.GEMINI_MODEL or 'not set'}"
                    if config.GEMINI_API_KEY else "No API key set; AI chat and tips won't work"
                ),
            ),
            IntegrationStatus(
                name="Email (SMTP)",
                configured=bool(config.SMTP_USER and config.SMTP_PASSWORD),
                detail=(
                    f"{config.SMTP_HOST}:{config.SMTP_PORT} as {mask_email(config.SMTP_USER)}"
                    if config.SMTP_USER and config.SMTP_PASSWORD
                    else "Not set up; sign-up codes can't be emailed"
                ),
            ),
            IntegrationStatus(
                name="Google sign-in",
                configured=bool(config.GOOGLE_CLIENT_ID),
                detail=(
                    f"Client ID {mask_secret(config.GOOGLE_CLIENT_ID)}"
                    if config.GOOGLE_CLIENT_ID else "Not set up; only email sign-in works"
                ),
            ),
            IntegrationStatus(
                name="Session signing key",
                configured=bool(config.JWT_SECRET),
                detail="Set (never shown)" if config.JWT_SECRET else "Missing; sign-in can't work",
            ),
        ]

        collections: List[CollectionCount] = []
        for name in REPORTED_COLLECTIONS:
            try:
                collections.append(
                    CollectionCount(name=name, documents=int(database[name].estimated_document_count()))
                )
            except Exception:  # pylint: disable=broad-except
                logger.warning("Could not count collection %s", name, exc_info=True)

        commit = os.getenv("VERCEL_GIT_COMMIT_SHA", "")
        return SystemOverview(
            environment="production" if config.ENV != "dev" else "development",
            version=commit[:7] if commit else "local build",
            services=services,
            integrations=integrations,
            collections=collections,
            backup=self.get_backup_status(),
        )

    # --- Backups and audit log --------------------------------------------------

    def get_backup_status(self) -> BackupStatus:
        """The most recently recorded backup"""
        latest = self.audit_repo.latest(AuditCategory.BACKUP)
        if not latest:
            return BackupStatus()
        _, _, note = latest.summary.partition(": ")
        try:
            # Backup entries keep the backup's own date in target_id
            day: Optional[date] = date.fromisoformat(latest.target_id or "")
        except ValueError:
            day = None
        return BackupStatus(
            last_backup_on=day,
            recorded_by=latest.actor_email,
            recorded_at=latest.created_at,
            note=note or None,
        )

    def record_backup(self, admin: User, data: BackupRecordCreate) -> BackupStatus:
        """Log that a backup was taken (Atlas free clusters don't back up automatically)"""
        if data.backed_up_on > today_in_ph():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The backup date can't be in the future",
            )
        self.audit_repo.record(
            admin,
            AuditCategory.BACKUP,
            "backup.recorded",
            f"Backup taken on {data.backed_up_on.isoformat()}: {data.note}",
            target_id=data.backed_up_on.isoformat(),
        )
        return self.get_backup_status()

    def list_audit_logs(
        self, category: Optional[AuditCategory], page: int, page_size: int
    ) -> AuditLogList:
        """Audit log entries, newest first"""
        entries = self.audit_repo.list_entries(category, (page - 1) * page_size, page_size)
        return AuditLogList(
            items=[AuditLogResponse(**entry.model_dump()) for entry in entries],
            total=self.audit_repo.count(category),
            page=page,
            page_size=page_size,
        )
