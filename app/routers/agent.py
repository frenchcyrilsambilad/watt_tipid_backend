"""
AI Agent endpoint routers
"""

import logging
from contextlib import aclosing
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.dependencies.auth import get_current_user
from app.dependencies.system import require_ai_enabled
from app.dependencies.subscription import require_ai_advisor
from app.dependencies.services import get_agent_service, get_conversation_service
from app.schemas.agent import ChatRequest, ChatResponse, StreamErrorEvent
from app.schemas.auth import User
from app.services.agent_service import AgentService, AgentServiceError
from app.services.conversation_service import ConversationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["AI Agent"])


@router.post(
    "/chat",
    status_code=status.HTTP_200_OK,
    response_model_exclude_none=True,
    dependencies=[Depends(require_ai_advisor), Depends(require_ai_enabled)],
)
async def chat(
    request: ChatRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    agent_service: Annotated[AgentService, Depends(get_agent_service)],
    conversations: Annotated[ConversationService, Depends(get_conversation_service)],
) -> ChatResponse:
    """
    Process chat interaction with WattTipid AI assistant
    """
    session = conversations.prepare(
        current_user.id, str(request.conversation_id), str(request.request_id), request.message,
    ) if request.conversation_id is not None else None
    try:
        if session is not None:
            return await conversations.chat(agent_service, session, current_user.first_name)
        response = await agent_service.chat(
            user_id=current_user.id,
            user_name=current_user.first_name,
            user_message=request.message,
            history=request.history,
        )
        return response
    except AgentServiceError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate AI response. Please try again later.",
        ) from e


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    dependencies=[Depends(require_ai_advisor), Depends(require_ai_enabled)],
)
async def chat_stream(
    request: ChatRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    agent_service: Annotated[AgentService, Depends(get_agent_service)],
    conversations: Annotated[ConversationService, Depends(get_conversation_service)],
) -> StreamingResponse:
    """
    Stream chat interaction with WattTipid AI assistant via Server-Sent Events (SSE)
    """
    # Prepare before sending HTTP headers so ownership/conflict errors retain
    # their normal 404/409 status instead of becoming misleading SSE successes.
    session = conversations.prepare(
        current_user.id, str(request.conversation_id), str(request.request_id), request.message,
    ) if request.conversation_id is not None else None

    async def event_generator():
        try:
            events = conversations.stream(agent_service, session, current_user.first_name) if session else agent_service.stream_chat(
                user_id=current_user.id,
                user_name=current_user.first_name,
                user_message=request.message,
                history=request.history,
            )
            async with aclosing(events):
                async for event in events:
                    yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
        except Exception as e:  # pylint: disable=broad-except
            logger.exception(
                "Error generating stream in chat_stream endpoint: %s", str(e)
            )
            err_event = StreamErrorEvent(
                error="Failed to generate AI response. Please try again later."
            )
            yield f"data: {err_event.model_dump_json()}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
