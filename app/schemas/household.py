"""Validated household details and the reference choices used by the form."""

from datetime import datetime
from typing import Annotated, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

HomeType = Literal["house", "apartment", "condominium", "townhouse", "boarding_house", "other"]
ProviderId = Literal["visayan_electric", "other"]
LocationText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ProviderText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]

HOME_TYPES = [
    {"id": "house", "label": "House"},
    {"id": "apartment", "label": "Apartment"},
    {"id": "condominium", "label": "Condominium"},
    {"id": "townhouse", "label": "Townhouse"},
    {"id": "boarding_house", "label": "Boarding house"},
    {"id": "other", "label": "Other home type"},
]
PROVIDERS = [
    {"id": "visayan_electric", "label": "Visayan Electric (VECO)"},
    {"id": "other", "label": "Other electricity provider"},
]


class HouseholdProfileWrite(BaseModel):
    """A complete replacement; ownership always comes from the session."""

    model_config = ConfigDict(extra="forbid")

    barangay: LocationText
    city: LocationText
    home_type: HomeType
    member_count: int = Field(strict=True, ge=1, le=100)
    electricity_provider_id: ProviderId
    electricity_provider_other_name: Optional[ProviderText] = None

    @model_validator(mode="after")
    def validate_provider_reference(self):
        if self.electricity_provider_id == "other":
            if self.electricity_provider_other_name is None:
                raise ValueError("Enter the name of your electricity provider")
        elif self.electricity_provider_other_name is not None:
            raise ValueError("An additional provider name is only allowed for Other")
        return self


class HouseholdProfile(HouseholdProfileWrite):
    updated_at: datetime


class HouseholdOption(BaseModel):
    id: str
    label: str


class HouseholdProfileResponse(BaseModel):
    profile: Optional[HouseholdProfile] = None
    registration_location: str = ""
    home_types: list[HouseholdOption]
    electricity_providers: list[HouseholdOption]
