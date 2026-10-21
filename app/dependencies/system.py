"""
System settings guard dependencies
"""

from fastapi import Depends

from app.dependencies.services import get_system_settings_service
from app.services.system_settings_service import SystemSettingsService


async def require_ai_enabled(
    service: SystemSettingsService = Depends(get_system_settings_service),
) -> None:
    """Reject AI requests while an admin has AI features turned off"""
    await service.ensure_ai_enabled()
