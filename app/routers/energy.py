"""
Appliance and Energy management endpoints
"""

from typing import List, Annotated, Literal
from fastapi import APIRouter, Depends, Query, status
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_appliance_service
from app.dependencies.subscription import require_replacement
from app.schemas.auth import User
from app.schemas.energy import ApplianceCreate, ApplianceUpdate, ApplianceResponse
from app.services.appliance_service import ApplianceService
from app.dependencies.repositories import get_appliance_repository, get_user_repository
from app.repositories.appliance import ApplianceRepository
from app.repositories.user import UserRepository
from app.schemas.replacement import ReplacementInput, ReplacementComparison, ReplacementRecommendation
from app.services.replacement_service import ReplacementService

router = APIRouter(prefix="/energy", tags=["Energy/Appliances"])


@router.post("/appliances/{appliance_id}/replacement-comparison", response_model=ReplacementComparison,
             dependencies=[Depends(require_replacement)])
def compare_replacement(
    appliance_id: str,
    data: ReplacementInput,
    current_user: Annotated[User, Depends(get_current_user)],
    appliances: Annotated[ApplianceRepository, Depends(get_appliance_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
):
    """An owner-only calculation. Does not modify appliances or contact a provider."""
    return ReplacementService(appliances, users).compare(current_user.id, appliance_id, data)


@router.get("/appliances/{appliance_id}/replacement-recommendations",
            response_model=list[ReplacementRecommendation], dependencies=[Depends(require_replacement)])
def recommend_replacements(
    appliance_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    appliances: Annotated[ApplianceRepository, Depends(get_appliance_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    current_capacity: Literal["ac_1hp", "fridge_210l"] | None = None,
    current_monthly_kwh: Annotated[float | None, Query(gt=0, le=10000)] = None,
    purchase_cost_php: Annotated[float | None, Query(ge=0, le=10000000)] = None,
) -> list[ReplacementRecommendation]:
    return ReplacementService(appliances, users).recommendations(
        current_user.id, appliance_id, current_capacity=current_capacity, current_monthly_kwh=current_monthly_kwh,
        purchase_cost_php=purchase_cost_php,
    )


@router.get(
    "/appliances",
    response_model=List[ApplianceResponse],
    status_code=status.HTTP_200_OK,
)
def get_appliances(
    current_user: Annotated[User, Depends(get_current_user)],
    appliance_service: Annotated[ApplianceService, Depends(get_appliance_service)],
):
    """Retrieve the list of all active and inactive appliances for the authenticated user"""
    return appliance_service.get_appliances(current_user.id)


@router.post(
    "/appliances", response_model=ApplianceResponse, status_code=status.HTTP_201_CREATED
)
def create_appliance(
    data: ApplianceCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    appliance_service: Annotated[ApplianceService, Depends(get_appliance_service)],
):
    """Add a new appliance under the authenticated user's profile"""
    return appliance_service.create_appliance(current_user.id, data)


@router.put(
    "/appliances/{appliance_id}",
    response_model=ApplianceResponse,
    status_code=status.HTTP_200_OK,
)
def update_appliance(
    appliance_id: str,
    data: ApplianceUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    appliance_service: Annotated[ApplianceService, Depends(get_appliance_service)],
):
    """Modify details of an existing appliance configuration owned by the user"""
    return appliance_service.update_appliance(current_user.id, appliance_id, data)


@router.delete("/appliances/{appliance_id}", status_code=status.HTTP_200_OK)
def delete_appliance(
    appliance_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    appliance_service: Annotated[ApplianceService, Depends(get_appliance_service)],
):
    """Remove an appliance configuration owned by the user"""
    appliance_service.delete_appliance(current_user.id, appliance_id)
    return {"message": "Appliance deleted successfully"}
