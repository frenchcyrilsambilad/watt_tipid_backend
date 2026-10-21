"""
Admin household data maintenance endpoints (admin role required)
"""

from typing import Annotated
from fastapi import APIRouter, Depends, Path, status

from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_admin_household_service
from app.schemas.admin_household import (
    AdminHouseholdResponse,
    AdminMonthlyEnergyUpdate,
    MonthlyEnergyRecord,
)
from app.schemas.auth import User
from app.schemas.energy import ApplianceResponse, ApplianceUpdate
from app.services.admin_household_service import AdminHouseholdService

router = APIRouter(
    prefix="/admin/users/{user_id}",
    tags=["Admin/Household Data"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
        404: {"description": "User or record not found"},
    },
)

MonthPath = Annotated[str, Path(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


@router.get(
    "/household", response_model=AdminHouseholdResponse, status_code=status.HTTP_200_OK
)
def get_household(
    user_id: str,
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminHouseholdService, Depends(get_admin_household_service)],
):
    """A household's account, appliances and bill history"""
    return service.get_household(user_id)


@router.put(
    "/appliances/{appliance_id}",
    response_model=ApplianceResponse,
    status_code=status.HTTP_200_OK,
)
def update_household_appliance(
    user_id: str,
    appliance_id: str,
    data: ApplianceUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminHouseholdService, Depends(get_admin_household_service)],
):
    """Correct one of the household's appliances"""
    return service.update_appliance(admin, user_id, appliance_id, data)


@router.delete("/appliances/{appliance_id}", status_code=status.HTTP_200_OK)
def remove_household_appliance(
    user_id: str,
    appliance_id: str,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminHouseholdService, Depends(get_admin_household_service)],
):
    """Remove an appliance (soft delete, same as the household's own delete)"""
    service.deactivate_appliance(admin, user_id, appliance_id)
    return {"message": "Appliance removed successfully"}


@router.put(
    "/monthly-energy/{month}",
    response_model=MonthlyEnergyRecord,
    status_code=status.HTTP_200_OK,
)
def update_household_month(
    user_id: str,
    month: MonthPath,
    data: AdminMonthlyEnergyUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminHouseholdService, Depends(get_admin_household_service)],
):
    """Correct an existing month's kWh or bill amount"""
    return service.update_month(admin, user_id, month, data)


@router.delete("/monthly-energy/{month}", status_code=status.HTTP_200_OK)
def delete_household_month(
    user_id: str,
    month: MonthPath,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[AdminHouseholdService, Depends(get_admin_household_service)],
):
    """Delete a month from the household's bill history"""
    service.delete_month(admin, user_id, month)
    return {"message": "Bill record deleted successfully"}
