from pydantic import BaseModel
from datetime import datetime


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    visitor_name: str | None = None
    visitor_email: str | None = None
    language: str | None = None


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    tokens_used: int
    status: str | None = None
    handoff: bool | None = None


class MessageResponse(BaseModel):
    id: str
    role: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationResponse(BaseModel):
    id: str
    session_id: str
    channel: str
    visitor_name: str | None
    visitor_email: str | None
    created_at: datetime
    message_count: int = 0

    model_config = {"from_attributes": True}


class ConversationDetailResponse(BaseModel):
    id: str
    session_id: str
    channel: str
    visitor_name: str | None
    visitor_email: str | None
    created_at: datetime
    messages: list[MessageResponse]

    model_config = {"from_attributes": True}
