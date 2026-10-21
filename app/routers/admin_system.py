"""
Admin system settings, security, status, backups and audit log (admin role required)
"""

from typing import Annotated, Optional
from fastapi import APIRouter, Depends, Query, status

from app.database.models import AuditCategory
from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_system_settings_service
from app.schemas.auth import User
from app.schemas.system import (
    AuditLogList,
    BackupRecordCreate,
    BackupStatus,
    SignOutEveryoneResult,
    SystemOverview,
    SystemSettingsResponse,
    SystemSettingsUpdate,
)
from app.services.system_settings_service import SystemSettingsService

router = APIRouter(
    prefix="/admin/system",
    tags=["Admin/System"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)

Service = Annotated[SystemSettingsService, Depends(get_system_settings_service)]


@router.get("/settings", response_model=SystemSettingsResponse, status_code=status.HTTP_200_OK)
async def get_settings(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Current system and security settings"""
    return await service.get_settings()


@router.put("/settings", response_model=SystemSettingsResponse, status_code=status.HTTP_200_OK)
async def update_settings(
    data: SystemSettingsUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Change system or security settings; each change is logged"""
    return await service.update_settings(admin, data)


@router.post(
    "/sign-out-everyone",
    response_model=SignOutEveryoneResult,
    status_code=status.HTTP_200_OK,
)
async def sign_out_everyone(
    admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """End every session except your own, effective immediately"""
    return await service.sign_out_everyone(admin)


@router.get("/overview", response_model=SystemOverview, status_code=status.HTTP_200_OK)
async def get_overview(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Environment, service health, integrations (secrets masked) and backup status"""
    return await service.get_overview()


@router.post(
    "/backups",
    response_model=BackupStatus,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"description": "Backup date in the future"}},
)
def record_backup(
    data: BackupRecordCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
):
    """Record that a database backup was taken"""
    return service.record_backup(admin, data)


@router.get("/audit-logs", response_model=AuditLogList, status_code=status.HTTP_200_OK)
def list_audit_logs(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Service,
    category: Optional[AuditCategory] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Admin actions and security events, newest first"""
    return service.list_audit_logs(category, page, page_size)
