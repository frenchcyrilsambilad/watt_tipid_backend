"""
Reference data for signed-in households: appliance presets and current electricity rates
"""

from typing import Annotated, List
from fastapi import APIRouter, Depends, status

from app.dependencies.auth import get_current_user
from app.dependencies.services import get_reference_data_service
from app.schemas.auth import User
from app.schemas.reference import AppliancePresetResponse, CurrentRateResponse
from app.services.reference_data_service import ReferenceDataService

router = APIRouter(prefix="/reference", tags=["Reference Data"])


@router.get(
    "/appliance-presets",
    response_model=List[AppliancePresetResponse],
    status_code=status.HTTP_200_OK,
)
def list_appliance_presets(
    _user: Annotated[User, Depends(get_current_user)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """Common appliances households can start from when adding one"""
    return service.list_presets(active_only=True)


@router.get(
    "/rates/current",
    response_model=List[CurrentRateResponse],
    status_code=status.HTTP_200_OK,
)
def list_current_rates(
    _user: Annotated[User, Depends(get_current_user)],
    service: Annotated[ReferenceDataService, Depends(get_reference_data_service)],
):
    """The rate each provider charges today"""
    return service.list_current_rates()
