"""Private, server-authored AI conversation history."""

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(default="New conversation", min_length=1, max_length=100)


class ConversationSummary(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    turn_count: int


class ConversationTurn(BaseModel):
    request_id: str
    user_message: str
    assistant_message: str | None = None
    status: Literal["completed", "failed", "interrupted"]
    created_at: datetime
    finished_at: datetime


class PendingConversationTurn(BaseModel):
    request_id: str
    user_message: str
    created_at: datetime
    status: Literal["pending", "interrupted"]


class ConversationDetail(ConversationSummary):
    turns: list[ConversationTurn]
    busy: bool
    pending_turn: PendingConversationTurn | None = None
