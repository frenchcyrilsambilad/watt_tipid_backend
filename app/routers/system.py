"""
Public system status for the landing page and household app
"""

from typing import Annotated
from fastapi import APIRouter, Depends, status

from app.dependencies.services import get_system_settings_service
from app.schemas.system import PublicSystemStatus
from app.services.system_settings_service import SystemSettingsService

router = APIRouter(prefix="/system", tags=["System"])


@router.get("/status", response_model=PublicSystemStatus, status_code=status.HTTP_200_OK)
async def get_system_status(
    service: Annotated[SystemSettingsService, Depends(get_system_settings_service)],
):
    """Whether the app is in maintenance, sign-ups are open and AI is available"""
    return await service.get_public_status()
