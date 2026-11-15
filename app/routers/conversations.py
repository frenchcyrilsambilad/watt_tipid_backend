"""Read and delete a household's own AI history, even when AI is disabled."""

from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Query, Response
from app.dependencies.auth import get_current_user
from app.dependencies.services import get_conversation_service
from app.dependencies.subscription import require_ai_advisor
from app.schemas.auth import User
from app.schemas.conversation import ConversationCreate, ConversationDetail, ConversationSummary
from app.services.conversation_service import ConversationService

router = APIRouter(prefix="/agents/conversations", tags=["AI history"])
CurrentUser = Annotated[User, Depends(get_current_user)]
Service = Annotated[ConversationService, Depends(get_conversation_service)]


@router.post("", status_code=201, dependencies=[Depends(require_ai_advisor)])
def create(data: ConversationCreate, user: CurrentUser, service: Service) -> ConversationSummary:
    return service.create(user.id, data)


@router.get("")
def list_conversations(user: CurrentUser, service: Service,
                       limit: Annotated[int, Query(ge=1, le=50)] = 20,
                       offset: Annotated[int, Query(ge=0, le=10000)] = 0) -> list[ConversationSummary]:
    return service.list(user.id, limit, offset)


@router.get("/{conversation_id}")
def detail(conversation_id: UUID, user: CurrentUser, service: Service) -> ConversationDetail:
    return service.detail(user.id, str(conversation_id))


@router.delete("/{conversation_id}", status_code=204)
def delete(conversation_id: UUID, user: CurrentUser, service: Service) -> Response:
    service.delete(user.id, str(conversation_id))
    return Response(status_code=204)
