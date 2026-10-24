"""Persist completed AI exchanges and safely resume their server-owned context."""

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Callable
from uuid import uuid4
from fastapi import HTTPException

from app.repositories.conversation import ConversationRepository, MAX_TURNS
from app.schemas.agent import (
    AgentStreamEvent, ChatHistoryMessage, ChatResponse,
    StreamCompleteEvent, StreamErrorEvent, StreamTokenEvent,
)
from app.schemas.conversation import (
    ConversationCreate, ConversationDetail, ConversationSummary,
    ConversationTurn, PendingConversationTurn,
)
from app.services.agent_service import AgentService, AgentServiceError

MAX_ANSWER_CHARS = 20_000
GENERATION_TIMEOUT_SECONDS = 90


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass
class PreparedTurn:
    user_id: str
    conversation_id: str
    request_id: str
    user_message: str
    token: str
    created_at: datetime
    history: list[ChatHistoryMessage]
    replay: str | None = None
    finished: bool = False


class ConversationService:
    def __init__(self, repo: ConversationRepository,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.repo = repo
        self.clock = clock

    @staticmethod
    def _summary(doc: dict[str, Any]) -> ConversationSummary:
        return ConversationSummary(**{**doc, "created_at": utc(doc["created_at"]),
                                      "updated_at": utc(doc["updated_at"])})

    def create(self, user_id: str, data: ConversationCreate) -> ConversationSummary:
        now = self.clock()
        doc = dict(id=str(uuid4()), user_id=user_id, title=data.title,
                   created_at=now, updated_at=now, turn_count=0, turns=[], deleted=False)
        self.repo.create(doc)
        return self._summary(doc)

    def list(self, user_id: str, limit: int, offset: int) -> list[ConversationSummary]:
        return [self._summary(doc) for doc in self.repo.list_for_user(user_id, limit, offset)]

    def _get(self, user_id: str, conversation_id: str) -> dict[str, Any]:
        doc = self.repo.get(user_id, conversation_id)
        if not doc:
            raise HTTPException(404, "Conversation not found")
        return doc

    def detail(self, user_id: str, conversation_id: str) -> ConversationDetail:
        doc = self._get(user_id, conversation_id)
        turns = [ConversationTurn.model_validate({**turn, "created_at": utc(turn["created_at"]),
                  "finished_at": utc(turn["finished_at"])}) for turn in doc["turns"]]
        busy = bool(doc.get("lock_until") and utc(doc["lock_until"]) > self.clock())
        pending = doc.get("pending")
        pending_turn = PendingConversationTurn.model_validate({
            **pending, "created_at": utc(pending["created_at"]),
            "status": "pending" if busy else "interrupted",
        }) if pending else None
        return ConversationDetail(**self._summary(doc).model_dump(), turns=turns,
                                  busy=busy, pending_turn=pending_turn)

    def delete(self, user_id: str, conversation_id: str) -> None:
        self._get(user_id, conversation_id)
        if not self.repo.delete(user_id, conversation_id, self.clock()):
            raise HTTPException(409, "Wait for the current reply before deleting this conversation")

    @staticmethod
    def _existing(doc: dict[str, Any], request_id: str, message: str) -> str | None:
        for turn in doc["turns"]:
            if turn["request_id"] == request_id:
                if turn["user_message"] != message:
                    raise HTTPException(409, "Request ID already used for a different message")
                if turn["status"] == "completed":
                    return str(turn["assistant_message"])
                raise HTTPException(409, "That attempt did not finish. Use a new request ID to retry; check any appliance changes first.")
        return None

    def prepare(self, user_id: str, conversation_id: str, request_id: str,
                message: str) -> PreparedTurn:
        now = self.clock()
        doc = self._get(user_id, conversation_id)
        replay = self._existing(doc, request_id, message)
        session = PreparedTurn(user_id, conversation_id, request_id, message,
                               str(uuid4()), now, [], replay)
        if replay is not None:
            session.finished = True
            return session
        claimed = self.repo.claim(user_id, conversation_id, session.token, now)
        if not claimed:
            raise HTTPException(409, "A reply is already in progress for this conversation")
        try:
            # Recheck the atomically claimed version: another request may have
            # completed between the first read and lock acquisition.
            replay = self._existing(claimed, request_id, message)
            if replay is not None:
                session.replay, session.finished = replay, True
                self.repo.release(user_id, conversation_id, session.token)
                return session
            if pending := claimed.get("pending"):
                self._append(session, {**pending, "assistant_message": None,
                                      "status": "interrupted", "finished_at": now})
                claimed["turn_count"] += 1
                if pending["request_id"] == request_id:
                    raise HTTPException(409, "Previous attempt was interrupted. Use a new request ID; check any appliance changes first.")
            if claimed["turn_count"] >= MAX_TURNS:
                raise HTTPException(409, "Conversation is full. Start a new conversation.")
            completed = [turn for turn in claimed["turns"] if turn["status"] == "completed"][-5:]
            for turn in completed:
                session.history.extend([
                    ChatHistoryMessage(role="user", content=turn["user_message"][:5000]),
                    ChatHistoryMessage(role="assistant", content=turn["assistant_message"][:5000]),
                ])
            if not self.repo.set_pending(user_id, conversation_id, session.token, {
                "request_id": request_id, "user_message": message, "created_at": now,
            }):
                raise HTTPException(409, "Conversation changed. Reload before retrying.")
            return session
        except BaseException:
            self.repo.release(user_id, conversation_id, session.token)
            raise

    def _append(self, session: PreparedTurn, turn: dict[str, Any]) -> None:
        if not self.repo.append_turn(session.user_id, session.conversation_id, session.token, turn):
            raise AgentServiceError("Conversation changed before the answer could be saved")

    def finish(self, session: PreparedTurn, answer: str | None, status: str) -> None:
        if session.finished:
            return
        if status == "completed" and (not answer or not answer.strip() or len(answer) > MAX_ANSWER_CHARS):
            raise AgentServiceError("AI answer was empty or exceeded the history limit")
        self._append(session, dict(request_id=session.request_id, user_message=session.user_message,
                                   assistant_message=answer, status=status,
                                   created_at=session.created_at, finished_at=self.clock()))
        session.finished = True

    def release(self, session: PreparedTurn) -> None:
        try:
            if not session.finished:
                self.finish(session, None, "interrupted")
        finally:
            self.repo.release(session.user_id, session.conversation_id, session.token)

    async def chat(self, agent: AgentService, session: PreparedTurn, user_name: str) -> ChatResponse:
        try:
            if session.replay is not None:
                answer = session.replay
            else:
                async with asyncio.timeout(GENERATION_TIMEOUT_SECONDS):
                    result = await agent.chat(user_id=session.user_id, user_name=user_name,
                                              user_message=session.user_message, history=session.history)
                answer = result.message
                self.finish(session, answer, "completed")
            return ChatResponse(message=answer, conversation_id=session.conversation_id,
                                request_id=session.request_id)
        except Exception as exc:
            if not session.finished:
                self.finish(session, None, "failed")
            raise AgentServiceError("Failed to generate or save the answer") from exc
        finally:
            self.release(session)

    async def stream(self, agent: AgentService, session: PreparedTurn,
                     user_name: str) -> AsyncGenerator[AgentStreamEvent, None]:
        try:
            if session.replay is not None:
                yield StreamTokenEvent(token=session.replay)
                yield StreamCompleteEvent(conversation_id=session.conversation_id, request_id=session.request_id)
                return
            tokens: list[str] = []
            size = 0
            async with asyncio.timeout(GENERATION_TIMEOUT_SECONDS):
                async with aclosing(agent.stream_chat(
                    user_id=session.user_id, user_name=user_name,
                    user_message=session.user_message, history=session.history,
                )) as events:
                    async for event in events:
                        if isinstance(event, StreamTokenEvent):
                            size += len(event.token)
                            if size > MAX_ANSWER_CHARS:
                                raise AgentServiceError("AI answer exceeded the history limit")
                            tokens.append(event.token)
                        if isinstance(event, StreamErrorEvent):
                            self.finish(session, None, "failed")
                            yield event
                            return
                        if isinstance(event, StreamCompleteEvent):
                            self.finish(session, "".join(tokens), "completed")
                            yield StreamCompleteEvent(conversation_id=session.conversation_id,
                                                      request_id=session.request_id)
                            return
                        yield event
            raise AgentServiceError("AI stream ended without a completion event")
        except Exception:
            if not session.finished:
                self.finish(session, None, "failed")
            yield StreamErrorEvent(error="The reply could not be completed or saved. Check history before retrying.")
        finally:
            self.release(session)
