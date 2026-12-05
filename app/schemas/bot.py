from pydantic import BaseModel, Field, field_validator
from datetime import datetime


class BotCreate(BaseModel):
    name: str
    description: str | None = None
    system_prompt: str = "You are a helpful assistant. Answer questions clearly and concisely."
    model: str = "gpt-4o-mini"
    temperature: float = 0.7
    max_tokens: int = 1000
    kb_only_mode: bool = False
    widget_config: dict | None = None
    whatsapp_phone_id: str | None = None
    whatsapp_api_token: str | None = None
    whatsapp_verify_token: str | None = None
    webhook_url: str | None = None
    lead_capture_enabled: bool = True

    @field_validator("max_tokens")
    @classmethod
    def clamp_max_tokens(cls, v):
        return max(100, min(4000, v))


class BotUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    kb_only_mode: bool | None = None
    widget_config: dict | None = None
    knowledge_base: dict | None = None
    whatsapp_phone_id: str | None = None
    whatsapp_api_token: str | None = None
    whatsapp_verify_token: str | None = None
    whatsapp_connected: bool | None = None
    webhook_url: str | None = None
    lead_capture_enabled: bool | None = None

    @field_validator("max_tokens")
    @classmethod
    def clamp_max_tokens(cls, v):
        if v is None:
            return v
        return max(100, min(4000, v))


class BotResponse(BaseModel):
    id: str
    name: str
    description: str | None
    system_prompt: str
    model: str
    temperature: float
    max_tokens: int
    kb_only_mode: bool
    widget_config: dict | None
    knowledge_base: dict | None = None
    rag_config: dict | None = None
    whatsapp_phone_id: str | None
    whatsapp_connected: bool = False
    webhook_url: str | None = None
    lead_capture_enabled: bool = True
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class KnowledgeBaseUpload(BaseModel):
    texts: list[str]


class DocumentUploadResponse(BaseModel):
    document_id: str
    document_name: str
    document_type: str
    chunk_count: int
    status: str
    error: str | None = None


class DocumentInfo(BaseModel):
    document_id: str
    document_name: str
    document_type: str
    chunk_count: int
    created_at: datetime


class RAGConfigUpdate(BaseModel):
    enabled: bool | None = None
    top_k: int | None = Field(None, ge=1, le=10)
    similarity_threshold: float | None = Field(None, ge=0.0, le=1.0)
