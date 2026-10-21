"""Household endpoints: no owner IDs are accepted from the client."""

from typing import Annotated
from fastapi import APIRouter, Depends
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import get_user_repository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.household import HouseholdProfile, HouseholdProfileResponse, HouseholdProfileWrite
from app.services.household_service import HouseholdService

router = APIRouter(prefix="/users/household", tags=["Household Profile"])


def get_household_service(repo: UserRepository = Depends(get_user_repository)) -> HouseholdService:
    return HouseholdService(repo)


@router.get("", response_model=HouseholdProfileResponse)
async def get_household(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[HouseholdService, Depends(get_household_service)],
):
    return service.get_profile(current_user.id)


@router.put("", response_model=HouseholdProfile)
async def save_household(
    data: HouseholdProfileWrite,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[HouseholdService, Depends(get_household_service)],
):
    return await service.save_profile(current_user.id, data)
