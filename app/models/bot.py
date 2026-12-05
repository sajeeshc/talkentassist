import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Text, DateTime, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class Bot(Base):
    __tablename__ = "bots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    # AI configuration
    system_prompt: Mapped[str] = mapped_column(
        Text,
        default="You are a helpful assistant. Answer questions clearly and concisely."
    )
    model: Mapped[str] = mapped_column(String(50), default="gpt-4o-mini")
    temperature: Mapped[float] = mapped_column(default=0.7)
    max_tokens: Mapped[int] = mapped_column(default=1000)

    # Knowledge base (JSON array of text chunks)
    knowledge_base: Mapped[dict | None] = mapped_column(JSON)
    kb_only_mode: Mapped[bool] = mapped_column(default=False)

    # RAG configuration
    rag_config: Mapped[dict | None] = mapped_column(JSON, default=lambda: {
        "enabled": True,
        "top_k": 5,
        "similarity_threshold": 0.7
    })

    # Widget customization
    widget_config: Mapped[dict | None] = mapped_column(JSON, default=lambda: {
        "primary_color": "#6366f1",
        "title": "Chat with us",
        "subtitle": "We typically reply within minutes",
        "position": "bottom-right",
        "welcome_message": "Hi! How can I help you today?"
    })

    # WhatsApp Business API (per-customer)
    whatsapp_phone_id: Mapped[str | None] = mapped_column(String(50), index=True)
    whatsapp_api_token: Mapped[str | None] = mapped_column(String(500))
    whatsapp_verify_token: Mapped[str | None] = mapped_column(String(500))
    whatsapp_connected: Mapped[bool] = mapped_column(default=False)

    # Lead capture & Webhooks
    lead_capture_enabled: Mapped[bool] = mapped_column(default=True)
    lead_capture_fields: Mapped[dict | None] = mapped_column(JSON, default=lambda: {
        "name": True,
        "email": True,
        "phone": False,
        "company": False,
    })
    webhook_url: Mapped[str | None] = mapped_column(String(500))
    webhook_events: Mapped[dict | None] = mapped_column(JSON, default=lambda: {
        "new_lead": True,
        "new_conversation": False,
        "handoff": True,
    })

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    # Relationships
    owner: Mapped["User"] = relationship("User", back_populates="bots")
    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="bot", cascade="all, delete-orphan")
    knowledge_chunks: Mapped[list["KnowledgeChunk"]] = relationship("KnowledgeChunk", back_populates="bot", cascade="all, delete-orphan")
    leads: Mapped[list["Lead"]] = relationship("Lead", back_populates="bot", cascade="all, delete-orphan")
