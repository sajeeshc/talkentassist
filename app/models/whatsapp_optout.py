import uuid
from datetime import datetime, timezone
from sqlalchemy import String, DateTime, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class WhatsAppOptOut(Base):
    """Per-bot suppression list. Numbers that replied STOP are never broadcast to
    again — the key protection against spam complaints that get a WhatsApp number banned.
    """
    __tablename__ = "whatsapp_opt_outs"
    __table_args__ = (UniqueConstraint("bot_id", "phone", name="uq_optout_bot_phone"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    bot_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(20), index=True, nullable=False)  # normalized E.164 digits
    reason: Mapped[str | None] = mapped_column(String(50), default="user_stop")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
