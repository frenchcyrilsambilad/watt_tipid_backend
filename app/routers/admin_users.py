"""
Admin user management endpoints (admin role required)
"""

from typing import Annotated, Literal, Optional
from fastapi import APIRouter, Depends, Query, status

from app.database.models import UserRole
from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_admin_user_service
from app.schemas.admin_user import (
    AdminUserCreate,
    AdminUserListResponse,
    AdminUserResponse,
    AdminUserStatusUpdate,
    AdminUserSummary,
    AdminUserUpdate,
)
from app.schemas.auth import User
from app.services.admin_user_service import AdminUserService

router = APIRouter(
    prefix="/admin/users",
    tags=["Admin/Users"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)


@router.get("/summary", response_model=AdminUserSummary, status_code=status.HTTP_200_OK)
def get_user_summary(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Account counts for the admin dashboard"""
    return service.get_summary()


@router.get("", response_model=AdminUserListResponse, status_code=status.HTTP_200_OK)
def list_users(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
    search: Annotated[Optional[str], Query(max_length=100)] = None,
    role: Optional[UserRole] = None,
    account_status: Annotated[
        Optional[Literal["active", "suspended"]], Query(alias="status")
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """List user accounts with optional search, role and status filters"""
    return service.list_users(search, role, account_status, page, page_size)


@router.post(
    "",
    response_model=AdminUserResponse,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"description": "Email already registered"}},
)
def create_user(
    data: AdminUserCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Create a user or admin account"""
    return service.create_user(admin, data)


@router.get(
    "/{user_id}",
    response_model=AdminUserResponse,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "User not found"}},
)
def get_user(
    user_id: str,
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Fetch one user account"""
    return service.get_user(user_id)


@router.put(
    "/{user_id}",
    response_model=AdminUserResponse,
    status_code=status.HTTP_200_OK,
    responses={
        400: {"description": "Email already registered or own role change"},
        404: {"description": "User not found"},
    },
)
async def update_user(
    user_id: str,
    data: AdminUserUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Edit a user's details or role"""
    return await service.update_user(admin, user_id, data)


@router.put(
    "/{user_id}/status",
    response_model=AdminUserResponse,
    status_code=status.HTTP_200_OK,
    responses={
        400: {"description": "Admins can't suspend their own account"},
        404: {"description": "User not found"},
    },
)
async def update_user_status(
    user_id: str,
    data: AdminUserStatusUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Suspend or reactivate a user account"""
    return await service.set_active(admin, user_id, data.is_active)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_200_OK,
    responses={
        400: {"description": "Admins can't delete their own account"},
        404: {"description": "User not found"},
    },
)
async def delete_user(
    user_id: str,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminUserService, Depends(get_admin_user_service)],
):
    """Permanently delete a user account and all of its household records"""
    await service.delete_user(admin, user_id)
    return {"message": "User deleted successfully"}
