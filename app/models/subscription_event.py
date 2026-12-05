import uuid
from datetime import datetime, timezone
from sqlalchemy import String, DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class SubscriptionEvent(Base):
    """Track subscription lifecycle events: upgrades, downgrades, cancellations, reactivations."""
    __tablename__ = "subscription_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    
    # Event type: upgraded, downgraded, cancelled, reactivated, expired, created
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    
    # Plan information at time of event
    from_plan: Mapped[str | None] = mapped_column(String(20))  # Previous plan
    to_plan: Mapped[str | None] = mapped_column(String(20))    # New plan (for upgrades/downgrades)
    
    # Status at time of event
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # active, cancelled, expired
    
    # Additional context
    description: Mapped[str | None] = mapped_column(Text)
    
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    
    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="subscription_events")
