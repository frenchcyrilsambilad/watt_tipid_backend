"""Household savings challenges. All dates and outcomes are server controlled."""

from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Query
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_challenge_service
from app.dependencies.subscription import require_new_challenge
from app.schemas.auth import User
from app.schemas.challenge import ChallengeStart, ChallengeComplete, ChallengeResponse
from app.services.challenge_service import ChallengeService

router = APIRouter(prefix="/challenges", tags=["30-Day Savings Challenge"])
CurrentUser = Annotated[User, Depends(get_current_user)]
Service = Annotated[ChallengeService, Depends(get_challenge_service)]


@router.post("", status_code=201, dependencies=[Depends(require_new_challenge)])
def start(data: ChallengeStart, user: CurrentUser, service: Service) -> ChallengeResponse:
    return service.start(user.id, data)


@router.get("")
def list_challenges(user: CurrentUser, service: Service,
                    limit: Annotated[int, Query(ge=1, le=50)] = 20,
                    offset: Annotated[int, Query(ge=0, le=10000)] = 0) -> list[ChallengeResponse]:
    return service.list(user.id, limit, offset)


@router.get("/{challenge_id}")
def detail(challenge_id: UUID, user: CurrentUser, service: Service) -> ChallengeResponse:
    return service.get(user.id, str(challenge_id))


@router.post("/{challenge_id}/complete")
def complete(challenge_id: UUID, data: ChallengeComplete,
             user: CurrentUser, service: Service) -> ChallengeResponse:
    return service.complete(user.id, str(challenge_id), data)


@router.post("/{challenge_id}/cancel")
def cancel(challenge_id: UUID, user: CurrentUser, service: Service) -> ChallengeResponse:
    return service.cancel(user.id, str(challenge_id))
