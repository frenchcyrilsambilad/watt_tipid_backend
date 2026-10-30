"""
Repository dependency injection providers.
"""

from app.database.mongodb import (
    users_collection,
    refresh_tokens_collection,
    appliances_collection,
    monthly_energy_collection,
    saving_tips_collection,
    saving_tip_sessions_collection,
    saving_tip_guards_collection,
    content_items_collection,
    appliance_presets_collection,
    electricity_rates_collection,
    system_settings_collection,
    audit_logs_collection,
    support_tickets_collection,
    bills_collection,
    conversations_collection,
    challenges_collection,
    subscription_plans_collection,
    subscription_accounts_collection,
)
from app.repositories.user import UserRepository
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.appliance import ApplianceRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.saving_tip import SavingTipRepository
from app.repositories.saving_tip_session import SavingTipSessionRepository
from app.repositories.saving_tip_guard import SavingTipGuardRepository
from app.repositories.content_item import ContentItemRepository
from app.repositories.appliance_preset import AppliancePresetRepository
from app.repositories.electricity_rate import ElectricityRateRepository
from app.repositories.report import ReportRepository
from app.repositories.system_settings import SystemSettingsRepository
from app.repositories.audit_log import AuditLogRepository
from app.repositories.support_ticket import SupportTicketRepository
from app.repositories.bill import BillRepository
from app.repositories.conversation import ConversationRepository
from app.repositories.challenge import ChallengeRepository
from app.repositories.subscription import SubscriptionRepository


def get_user_repository() -> UserRepository:
    """Dependency provider for UserRepository"""
    return UserRepository(users_collection)


def get_refresh_token_repository() -> RefreshTokenRepository:
    """Dependency provider for RefreshTokenRepository"""
    return RefreshTokenRepository(refresh_tokens_collection)


def get_appliance_repository() -> ApplianceRepository:
    """Dependency provider for ApplianceRepository"""
    return ApplianceRepository(appliances_collection)


def get_monthly_energy_repository() -> MonthlyEnergyRepository:
    """Dependency provider for MonthlyEnergyRepository"""
    return MonthlyEnergyRepository(monthly_energy_collection, bills_collection)


def get_saving_tip_repository() -> SavingTipRepository:
    """Dependency provider for SavingTipRepository"""
    return SavingTipRepository(saving_tips_collection)


def get_saving_tip_session_repository() -> SavingTipSessionRepository:
    """Dependency provider for SavingTipSessionRepository"""
    return SavingTipSessionRepository(saving_tip_sessions_collection)


def get_saving_tip_guard_repository() -> SavingTipGuardRepository:
    return SavingTipGuardRepository(saving_tip_guards_collection)


def get_content_item_repository() -> ContentItemRepository:
    """Dependency provider for ContentItemRepository"""
    return ContentItemRepository(content_items_collection)


def get_appliance_preset_repository() -> AppliancePresetRepository:
    """Dependency provider for AppliancePresetRepository"""
    return AppliancePresetRepository(appliance_presets_collection)


def get_electricity_rate_repository() -> ElectricityRateRepository:
    """Dependency provider for ElectricityRateRepository"""
    return ElectricityRateRepository(electricity_rates_collection)


def get_report_repository() -> ReportRepository:
    """Dependency provider for ReportRepository"""
    return ReportRepository(
        users=users_collection,
        monthly_energy=monthly_energy_collection,
        appliances=appliances_collection,
        sessions=saving_tip_sessions_collection,
        tips=saving_tips_collection,
        bills=bills_collection,
        subscription_accounts=subscription_accounts_collection,
    )


def get_system_settings_repository() -> SystemSettingsRepository:
    """Dependency provider for SystemSettingsRepository"""
    return SystemSettingsRepository(system_settings_collection)


def get_audit_log_repository() -> AuditLogRepository:
    """Dependency provider for AuditLogRepository"""
    return AuditLogRepository(audit_logs_collection)


def get_support_ticket_repository() -> SupportTicketRepository:
    """Dependency provider for SupportTicketRepository"""
    return SupportTicketRepository(support_tickets_collection)


def get_bill_repository() -> BillRepository:
    """Dependency provider for BillRepository"""
    return BillRepository(bills_collection)


def get_conversation_repository() -> ConversationRepository:
    return ConversationRepository(conversations_collection)


def get_challenge_repository() -> ChallengeRepository:
    return ChallengeRepository(challenges_collection)


def get_subscription_repository() -> SubscriptionRepository:
    return SubscriptionRepository(subscription_plans_collection, subscription_accounts_collection)
