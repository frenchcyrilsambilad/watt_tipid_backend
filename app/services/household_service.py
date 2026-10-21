"""Read and save the household belonging to the signed-in account."""

from datetime import datetime, timezone
from fastapi import HTTPException
from app.database.redis import redis_client
from app.repositories.user import UserRepository
from app.schemas.household import (
    HOME_TYPES, PROVIDERS, HouseholdOption, HouseholdProfile, HouseholdProfileResponse, HouseholdProfileWrite,
)


class HouseholdService:
    def __init__(self, user_repo: UserRepository):
        self.user_repo = user_repo

    def get_profile(self, user_id: str) -> HouseholdProfileResponse:
        user = self.user_repo.get_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return HouseholdProfileResponse(
            profile=user.household_profile,
            registration_location=user.barangay_city,
            home_types=[HouseholdOption(**option) for option in HOME_TYPES],
            electricity_providers=[HouseholdOption(**option) for option in PROVIDERS],
        )

    async def save_profile(self, user_id: str, data: HouseholdProfileWrite) -> HouseholdProfile:
        if self.user_repo.get_by_id(user_id) is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        profile = HouseholdProfile(**data.model_dump(), updated_at=datetime.now(timezone.utc))
        if not self.user_repo.save_household_profile(user_id, profile):
            raise HTTPException(status_code=404, detail="User profile not found")
        # /auth/me must see the same location after a household update.
        await redis_client.delete(f"user:{user_id}")
        return profile
