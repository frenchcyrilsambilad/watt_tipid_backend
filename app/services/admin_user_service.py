"""
Admin user management business logic
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import HTTPException, status

from app.core.security import hash_password
from app.database.models import AuditCategory, UserInDB, UserRole
from app.repositories.audit_log import AuditLogRepository
from app.repositories.support_ticket import SupportTicketRepository
from app.repositories.bill import BillRepository
from app.repositories.conversation import ConversationRepository
from app.repositories.challenge import ChallengeRepository
from app.repositories.saving_tip_guard import SavingTipGuardRepository
from app.database.redis import redis_client
from app.repositories.appliance import ApplianceRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.saving_tip import SavingTipRepository
from app.repositories.saving_tip_session import SavingTipSessionRepository
from app.repositories.user import UserRepository
from app.repositories.subscription import SubscriptionRepository
from app.schemas.admin_user import (
    AdminUserCreate,
    AdminUserListResponse,
    AdminUserResponse,
    AdminUserSummary,
    AdminUserUpdate,
)
from app.schemas.auth import User

logger = logging.getLogger(__name__)

AccountStatus = Literal["active", "suspended"]


def to_admin_user_response(user: UserInDB) -> AdminUserResponse:
    """An account as shown to admins, without credentials"""
    sign_in_methods: List[Literal["password", "google"]] = []
    if user.password:
        sign_in_methods.append("password")
    if user.google_id:
        sign_in_methods.append("google")

    return AdminUserResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        barangay_city=user.barangay_city,
        role=user.role,
        is_active=user.is_active,
        sign_in_methods=sign_in_methods,
        email_verified_at=user.email_verified_at,
        created_at=user.created_at,
    )


class AdminUserService:
    """Coordinates admin-only account listing, creation, edits, suspension and deletion"""

    def __init__(
        self,
        user_repo: UserRepository,
        token_repo: RefreshTokenRepository,
        appliance_repo: ApplianceRepository,
        energy_repo: MonthlyEnergyRepository,
        tip_repo: SavingTipRepository,
        session_repo: SavingTipSessionRepository,
        audit_repo: AuditLogRepository,
        ticket_repo: SupportTicketRepository,
        bill_repo: BillRepository,
        conversation_repo: ConversationRepository | None = None,
        challenge_repo: ChallengeRepository | None = None,
        tip_guard_repo: SavingTipGuardRepository | None = None,
        subscription_repo: SubscriptionRepository | None = None,
    ):
        self.user_repo = user_repo
        self.token_repo = token_repo
        self.appliance_repo = appliance_repo
        self.energy_repo = energy_repo
        self.tip_repo = tip_repo
        self.session_repo = session_repo
        self.audit = audit_repo
        self.ticket_repo = ticket_repo
        self.bill_repo = bill_repo
        self.conversation_repo = conversation_repo
        self.challenge_repo = challenge_repo
        self.tip_guard_repo = tip_guard_repo
        self.subscription_repo = subscription_repo

    @staticmethod
    def _to_response(user: UserInDB) -> AdminUserResponse:
        return to_admin_user_response(user)

    def _get_or_404(self, user_id: str) -> UserInDB:
        user = self.user_repo.get_by_id(user_id)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )
        return user

    @staticmethod
    def _ensure_not_self(admin: User, user_id: str, action: str) -> None:
        """Stop admins from locking themselves out of the admin area"""
        if admin.id == user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"You can't {action} your own account.",
            )

    @staticmethod
    async def _clear_cached_user(user_id: str) -> None:
        await redis_client.delete(f"user:{user_id}")

    def get_summary(self) -> AdminUserSummary:
        """Count accounts for the admin dashboard"""
        build = self.user_repo.build_admin_filter
        week_ago = datetime.now(timezone.utc) - timedelta(days=7)
        return AdminUserSummary(
            total_users=self.user_repo.count_users(build()),
            active_users=self.user_repo.count_users(build(is_active=True)),
            suspended_users=self.user_repo.count_users(build(is_active=False)),
            admins=self.user_repo.count_users(build(role=UserRole.ADMIN.value)),
            new_last_7_days=self.user_repo.count_users(
                {"created_at": {"$gte": week_ago}}
            ),
        )

    def list_users(
        self,
        search: Optional[str],
        role: Optional[UserRole],
        account_status: Optional[AccountStatus],
        page: int,
        page_size: int,
    ) -> AdminUserListResponse:
        """List accounts with search, role and status filters"""
        is_active = None if account_status is None else account_status == "active"
        query = self.user_repo.build_admin_filter(
            search=search,
            role=role.value if role else None,
            is_active=is_active,
        )
        users = self.user_repo.list_users(
            query, skip=(page - 1) * page_size, limit=page_size
        )
        return AdminUserListResponse(
            items=[self._to_response(user) for user in users],
            total=self.user_repo.count_users(query),
            page=page,
            page_size=page_size,
        )

    def get_user(self, user_id: str) -> AdminUserResponse:
        """Fetch one account"""
        return self._to_response(self._get_or_404(user_id))

    def create_user(self, admin: User, data: AdminUserCreate) -> AdminUserResponse:
        """Create an account on behalf of a household or another admin"""
        email = data.email.strip().lower()
        if self.user_repo.get_by_email(email):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered",
            )

        user = UserInDB(
            id=str(uuid.uuid4()),
            email=email,
            password=hash_password(data.password),
            first_name=data.first_name,
            last_name=data.last_name,
            barangay_city=data.barangay_city,
            role=data.role,
            is_active=True,
        )
        self.user_repo.create_user(user)
        logger.info("Admin %s created %s account %s", admin.id, user.role.value, user.id)
        self.audit.record(
            admin, AuditCategory.ACCOUNTS, "user.create",
            f"Created {user.role.value} account {user.email}", user.id,
        )
        return self._to_response(user)

    async def update_user(
        self, admin: User, user_id: str, data: AdminUserUpdate
    ) -> AdminUserResponse:
        """Edit account details and role"""
        user = self._get_or_404(user_id)
        changes = data.model_dump(exclude_unset=True, exclude_none=True)

        if "role" in changes:
            if changes["role"] != user.role:
                self._ensure_not_self(admin, user_id, "change the role of")
            changes["role"] = changes["role"].value

        if "email" in changes:
            new_email = changes["email"].strip().lower()
            if new_email != user.email:
                existing = self.user_repo.get_by_email(new_email)
                if existing and existing.id != user_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Email already registered",
                    )
            changes["email"] = new_email

        if changes:
            self.user_repo.update_fields(user_id, changes)
            await self._clear_cached_user(user_id)
            logger.info(
                "Admin %s updated user %s fields: %s",
                admin.id,
                user_id,
                ", ".join(sorted(changes)),
            )
            role_note = f" (role: {changes['role']})" if "role" in changes else ""
            self.audit.record(
                admin, AuditCategory.ACCOUNTS, "user.update",
                f"Edited {user.email}: {', '.join(sorted(changes))}{role_note}", user_id,
            )

        return self._to_response(self._get_or_404(user_id))

    async def set_active(
        self, admin: User, user_id: str, is_active: bool
    ) -> AdminUserResponse:
        """Suspend (signs the user out everywhere) or reactivate an account"""
        if not is_active:
            self._ensure_not_self(admin, user_id, "suspend")
        user = self._get_or_404(user_id)

        if user.is_active != is_active:
            self.user_repo.update_fields(user_id, {"is_active": is_active})
            if not is_active:
                self.token_repo.revoke_all_user_tokens(user_id)
            await self._clear_cached_user(user_id)
            logger.info(
                "Admin %s %s user %s",
                admin.id,
                "reactivated" if is_active else "suspended",
                user_id,
            )
            self.audit.record(
                admin, AuditCategory.ACCOUNTS,
                "user.reactivate" if is_active else "user.suspend",
                f"{'Reactivated' if is_active else 'Suspended'} {user.email}", user_id,
            )

        return self._to_response(self._get_or_404(user_id))

    async def delete_user(self, admin: User, user_id: str) -> None:
        """Permanently delete an account and all of its household records"""
        self._ensure_not_self(admin, user_id, "delete")
        user = self._get_or_404(user_id)

        self.tip_repo.delete_all_by_user(user_id)
        self.session_repo.delete_all_by_user(user_id)
        self.appliance_repo.delete_all_by_user(user_id)
        self.energy_repo.delete_all_by_user(user_id)
        self.token_repo.delete_all_by_user(user_id)
        self.ticket_repo.delete_all_by_user(user_id)
        self.bill_repo.delete_all_by_user(user_id)
        if self.conversation_repo is not None:
            self.conversation_repo.delete_all_by_user(user_id)
        if self.challenge_repo is not None:
            self.challenge_repo.delete_all_by_user(user_id)
        if self.tip_guard_repo is not None:
            self.tip_guard_repo.delete_all_by_user(user_id)
        if self.subscription_repo is not None:
            self.subscription_repo.delete_all_by_user(user_id)
        self.user_repo.delete_user(user_id)
        await self._clear_cached_user(user_id)
        logger.info("Admin %s deleted user %s and their records", admin.id, user_id)
        self.audit.record(
            admin, AuditCategory.ACCOUNTS, "user.delete",
            f"Deleted {user.email} and their household records", user_id,
        )
