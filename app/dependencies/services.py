"""
Service dependency injection providers.
"""

from fastapi import Depends, HTTPException
from app.dependencies.repositories import (
    get_user_repository,
    get_refresh_token_repository,
    get_appliance_repository,
    get_monthly_energy_repository,
    get_saving_tip_repository,
    get_saving_tip_session_repository,
    get_saving_tip_guard_repository,
    get_content_item_repository,
    get_appliance_preset_repository,
    get_electricity_rate_repository,
    get_report_repository,
    get_system_settings_repository,
    get_audit_log_repository,
    get_support_ticket_repository,
    get_bill_repository,
    get_conversation_repository,
    get_challenge_repository,
    get_subscription_repository,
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
from app.services.conversation_service import ConversationService
from app.services.challenge_service import ChallengeService

from app.services.auth_service import AuthService
from app.services.appliance_service import ApplianceService
from app.services.dashboard_service import DashboardService
from app.services.user_settings_service import UserSettingsService
from app.services.email_service import EmailService
from app.services.web_search_service import WebSearchService
from app.services.agent_service import AgentService
from app.services.saving_tip_service import SavingTipService
from app.services.admin_user_service import AdminUserService
from app.services.content_service import ContentService
from app.services.reference_data_service import ReferenceDataService
from app.services.admin_household_service import AdminHouseholdService
from app.services.report_service import ReportService
from app.services.system_settings_service import SystemSettingsService
from app.services.support_service import SupportService
from app.services.bill_service import BillService
from app.services.bill_extractor import BillExtractor
from app.core.config import GEMINI_API_KEY, GEMINI_MODEL

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI


def get_email_service() -> EmailService:
    """Dependency provider for EmailService"""
    return EmailService()


def get_web_search_service() -> WebSearchService:
    """Dependency provider for WebSearchService"""
    return WebSearchService()


def get_auth_service(
    user_repo: UserRepository = Depends(get_user_repository),
    token_repo: RefreshTokenRepository = Depends(get_refresh_token_repository),
    email_service: EmailService = Depends(get_email_service),
) -> AuthService:
    """Dependency provider for AuthService"""
    return AuthService(user_repo, token_repo, email_service)


def get_appliance_service(
    app_repo: ApplianceRepository = Depends(get_appliance_repository),
    saving_tip_repo: SavingTipRepository = Depends(get_saving_tip_repository),
    subscriptions: SubscriptionRepository = Depends(get_subscription_repository),
) -> ApplianceService:
    """Dependency provider for ApplianceService"""
    return ApplianceService(app_repo, saving_tip_repo, subscriptions)


def get_dashboard_service(
    app_repo: ApplianceRepository = Depends(get_appliance_repository),
    energy_repo: MonthlyEnergyRepository = Depends(get_monthly_energy_repository),
    user_repo: UserRepository = Depends(get_user_repository),
) -> DashboardService:
    """Dependency provider for DashboardService"""
    return DashboardService(app_repo, energy_repo, user_repo)


def get_user_settings_service(
    user_repo: UserRepository = Depends(get_user_repository),
    token_repo: RefreshTokenRepository = Depends(get_refresh_token_repository),
    email_service: EmailService = Depends(get_email_service),
) -> UserSettingsService:
    """Dependency provider for UserSettingsService"""
    return UserSettingsService(user_repo, token_repo, email_service)


def get_gemini_model() -> BaseChatModel:
    """Dependency provider for Gemini Chat model returning BaseChatModel abstraction"""
    if not GEMINI_API_KEY.strip() or not GEMINI_MODEL.strip():
        raise HTTPException(503, "AI generation is not configured. Saved tips and reports are still available.")
    return ChatGoogleGenerativeAI(
        model=GEMINI_MODEL,
        google_api_key=GEMINI_API_KEY,
    )


def get_agent_service(
    model: BaseChatModel = Depends(get_gemini_model),
    appliance_service: ApplianceService = Depends(get_appliance_service),
    dashboard_service: DashboardService = Depends(get_dashboard_service),
    web_search_service: WebSearchService = Depends(get_web_search_service),
) -> AgentService:
    """Dependency provider for AgentService"""
    return AgentService(model, appliance_service, dashboard_service, web_search_service)


def get_saving_tip_service(
    saving_tip_session_repo: SavingTipSessionRepository = Depends(
        get_saving_tip_session_repository
    ),
    saving_tip_repo: SavingTipRepository = Depends(get_saving_tip_repository),
    appliance_repo: ApplianceRepository = Depends(get_appliance_repository),
    user_repo: UserRepository = Depends(get_user_repository),
    web_search_service: WebSearchService = Depends(get_web_search_service),
    bill_repo: BillRepository = Depends(get_bill_repository),
    guard_repo: SavingTipGuardRepository = Depends(get_saving_tip_guard_repository),
) -> SavingTipService:
    """Saved-tip reads/updates use repositories only, without initializing Gemini."""
    return SavingTipService(
        saving_tip_session_repo,
        saving_tip_repo,
        appliance_repo,
        user_repo,
        web_search_service,
        None,
        bill_repo,
        guard_repo,
    )


def get_saving_tip_generation_service(
    service: SavingTipService = Depends(get_saving_tip_service),
    model: BaseChatModel = Depends(get_gemini_model),
) -> SavingTipService:
    """Only generation needs a configured provider; resolve it before creating a session."""
    service.model = model
    return service


def get_admin_user_service(
    user_repo: UserRepository = Depends(get_user_repository),
    token_repo: RefreshTokenRepository = Depends(get_refresh_token_repository),
    appliance_repo: ApplianceRepository = Depends(get_appliance_repository),
    energy_repo: MonthlyEnergyRepository = Depends(get_monthly_energy_repository),
    tip_repo: SavingTipRepository = Depends(get_saving_tip_repository),
    session_repo: SavingTipSessionRepository = Depends(get_saving_tip_session_repository),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
    ticket_repo: SupportTicketRepository = Depends(get_support_ticket_repository),
    bill_repo: BillRepository = Depends(get_bill_repository),
    conversation_repo: ConversationRepository = Depends(get_conversation_repository),
    challenge_repo: ChallengeRepository = Depends(get_challenge_repository),
    tip_guard_repo: SavingTipGuardRepository = Depends(get_saving_tip_guard_repository),
    subscription_repo: SubscriptionRepository = Depends(get_subscription_repository),
) -> AdminUserService:
    """Dependency provider for AdminUserService"""
    return AdminUserService(
        user_repo,
        token_repo,
        appliance_repo,
        energy_repo,
        tip_repo,
        session_repo,
        audit_repo,
        ticket_repo,
        bill_repo,
        conversation_repo,
        challenge_repo,
        tip_guard_repo,
        subscription_repo,
    )


def get_conversation_service(
    repo: ConversationRepository = Depends(get_conversation_repository),
) -> ConversationService:
    return ConversationService(repo)


def get_challenge_service(
    repo: ChallengeRepository = Depends(get_challenge_repository),
    bills: BillRepository = Depends(get_bill_repository),
) -> ChallengeService:
    return ChallengeService(repo, bills)


def get_content_service(
    content_repo: ContentItemRepository = Depends(get_content_item_repository),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
) -> ContentService:
    """Dependency provider for ContentService"""
    return ContentService(content_repo, audit_repo)


def get_reference_data_service(
    preset_repo: AppliancePresetRepository = Depends(get_appliance_preset_repository),
    rate_repo: ElectricityRateRepository = Depends(get_electricity_rate_repository),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
) -> ReferenceDataService:
    """Dependency provider for ReferenceDataService"""
    return ReferenceDataService(preset_repo, rate_repo, audit_repo)


def get_bill_extractor() -> BillExtractor:
    """Dependency provider for the AI bill reader"""
    return BillExtractor()


def get_bill_service(
    bill_repo: BillRepository = Depends(get_bill_repository),
    energy_repo: MonthlyEnergyRepository = Depends(get_monthly_energy_repository),
    user_repo: UserRepository = Depends(get_user_repository),
    extractor: BillExtractor = Depends(get_bill_extractor),
) -> BillService:
    """Dependency provider for BillService"""
    return BillService(bill_repo, energy_repo, user_repo, extractor)


def get_admin_household_service(
    user_repo: UserRepository = Depends(get_user_repository),
    energy_repo: MonthlyEnergyRepository = Depends(get_monthly_energy_repository),
    appliance_service: ApplianceService = Depends(get_appliance_service),
    dashboard_service: DashboardService = Depends(get_dashboard_service),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
    bill_service: BillService = Depends(get_bill_service),
) -> AdminHouseholdService:
    """Dependency provider for AdminHouseholdService"""
    return AdminHouseholdService(
        user_repo, energy_repo, appliance_service, dashboard_service, audit_repo, bill_service
    )


def get_report_service(
    report_repo: ReportRepository = Depends(get_report_repository),
) -> ReportService:
    """Dependency provider for ReportService"""
    return ReportService(report_repo)


def get_system_settings_service(
    settings_repo: SystemSettingsRepository = Depends(get_system_settings_repository),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
    token_repo: RefreshTokenRepository = Depends(get_refresh_token_repository),
) -> SystemSettingsService:
    """Dependency provider for SystemSettingsService"""
    return SystemSettingsService(settings_repo, audit_repo, token_repo)


def get_support_service(
    ticket_repo: SupportTicketRepository = Depends(get_support_ticket_repository),
    audit_repo: AuditLogRepository = Depends(get_audit_log_repository),
) -> SupportService:
    """Dependency provider for SupportService"""
    return SupportService(ticket_repo, audit_repo)
