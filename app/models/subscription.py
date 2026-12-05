import uuid
from datetime import datetime, timezone
from sqlalchemy import String, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), unique=True, nullable=False)
    plan: Mapped[str] = mapped_column(String(20), default="free")  # free, starter, pro, business, enterprise
    stripe_customer_id: Mapped[str | None] = mapped_column(String(100))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active, cancelled, past_due

    # Usage tracking
    messages_used: Mapped[int] = mapped_column(Integer, default=0)
    messages_limit: Mapped[int] = mapped_column(Integer, default=500)  # Free tier
    bots_limit: Mapped[int] = mapped_column(Integer, default=1)  # Free tier
    knowledge_chunks_limit: Mapped[int] = mapped_column(Integer, default=100)  # Free tier
    # WhatsApp broadcast quota — separate meter so a campaign can't drain AI chat credits
    broadcast_used: Mapped[int] = mapped_column(Integer, default=0)
    broadcast_limit: Mapped[int] = mapped_column(Integer, default=0)  # Free tier: no broadcasts

    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="subscription")


# Plan configuration
PLANS = {
    "free": {
        "name": "Free",
        "price": 0,
        "messages_limit": 500,
        "bots_limit": 1,
        "knowledge_chunks_limit": 100,
        "broadcast_limit": 0,
        "features": ["1 chatbot", "500 messages/month", "100 KB chunks", "Web widget", "Basic analytics"]
    },
    "starter": {
        "name": "Starter",
        "price": 999,
        "messages_limit": 5000,
        "bots_limit": 2,
        "knowledge_chunks_limit": 500,
        "broadcast_limit": 250,
        "features": ["2 chatbots", "5,000 messages/month", "500 KB chunks", "Web widget", "WhatsApp integration", "250 WhatsApp broadcasts/month", "Conversation history", "Email support"]
    },
    "pro": {
        "name": "Pro",
        "price": 2999,
        "messages_limit": 15000,
        "bots_limit": 5,
        "knowledge_chunks_limit": 2000,
        "broadcast_limit": 2000,
        "features": ["5 chatbots", "15,000 messages/month", "2,000 KB chunks", "All channels", "WhatsApp integration", "2,000 WhatsApp broadcasts/month", "Custom branding", "Priority support", "Advanced analytics"]
    },
    "business": {
        "name": "Business",
        "price": 7999,
        "messages_limit": 50000,
        "bots_limit": 15,
        "knowledge_chunks_limit": 10000,
        "broadcast_limit": 10000,
        "features": ["15 chatbots", "50,000 messages/month", "10,000 KB chunks", "All channels", "WhatsApp integration", "10,000 WhatsApp broadcasts/month", "Custom branding", "API access", "Priority support", "Advanced analytics"]
    },
    "enterprise": {
        "name": "Enterprise",
        "price": 14999,
        "messages_limit": 100000,
        "bots_limit": 50,
        "knowledge_chunks_limit": 100000,
        "broadcast_limit": 50000,
        "features": ["50 chatbots", "100,000 messages/month", "100,000 KB chunks", "All channels", "WhatsApp integration", "50,000 WhatsApp broadcasts/month", "API access", "Webhook integrations", "Priority email support"]
    }
}
