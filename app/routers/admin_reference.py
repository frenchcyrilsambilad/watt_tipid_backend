"""
Admin reference data endpoints: appliance presets and electricity rates (admin role required)
"""

from typing import Annotated, List
from fastapi import APIRouter, Depends, status

from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_reference_data_service
from app.schemas.auth import User
from app.schemas.reference import (
    AppliancePresetCreate,
    AppliancePresetResponse,
    AppliancePresetUpdate,
    ElectricityRateCreate,
    ElectricityRateResponse,
    ElectricityRateUpdate,
)
from app.services.reference_data_service import ReferenceDataService

router = APIRouter(
    prefix="/admin/reference",
    tags=["Admin/Reference Data"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)


@router.get(
    "/appliance-presets",
    response_model=List[AppliancePresetResponse],
    status_code=status.HTTP_200_OK,
)
def list_presets(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """All appliance presets, including hidden ones"""
    return service.list_presets(active_only=False)


@router.post(
    "/appliance-presets",
    response_model=AppliancePresetResponse,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"description": "A preset with that name already exists"}},
)
def create_preset(
    data: AppliancePresetCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Add a common appliance households can pick from"""
    return service.create_preset(admin, data)


@router.put(
    "/appliance-presets/{preset_id}",
    response_model=AppliancePresetResponse,
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Appliance preset not found"}},
)
def update_preset(
    preset_id: str,
    data: AppliancePresetUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Edit a preset, or hide it from households"""
    return service.update_preset(admin, preset_id, data)


@router.delete(
    "/appliance-presets/{preset_id}",
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Appliance preset not found"}},
)
def delete_preset(
    preset_id: str,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Delete a preset; households keep appliances they already added"""
    service.delete_preset(admin, preset_id)
    return {"message": "Appliance preset deleted successfully"}


@router.get(
    "/rates",
    response_model=List[ElectricityRateResponse],
    status_code=status.HTTP_200_OK,
)
def list_rates(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Every rate record with its effective period"""
    return service.list_rates()


@router.post(
    "/rates",
    response_model=ElectricityRateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"description": "The provider already has a rate on that date"}},
)
def create_rate(
    data: ElectricityRateCreate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Record a provider's rate from a date; earlier rates stay as history"""
    return service.create_rate(admin, data)


@router.put(
    "/rates/{rate_id}",
    response_model=ElectricityRateResponse,
    status_code=status.HTTP_200_OK,
    responses={
        400: {"description": "Rate already in effect (only notes can change)"},
        404: {"description": "Electricity rate not found"},
    },
)
def update_rate(
    rate_id: str,
    data: ElectricityRateUpdate,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Edit an upcoming rate, or the notes of a rate already in effect"""
    return service.update_rate(admin, rate_id, data)


@router.delete(
    "/rates/{rate_id}",
    status_code=status.HTTP_200_OK,
    responses={
        400: {"description": "Rate already in effect"},
        404: {"description": "Electricity rate not found"},
    },
)
def delete_rate(
    rate_id: str,
    admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Delete a rate that hasn't taken effect yet"""
    service.delete_rate(admin, rate_id)
    return {"message": "Electricity rate deleted successfully"}
