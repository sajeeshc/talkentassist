import uuid
import secrets
from datetime import datetime, timezone
from sqlalchemy import String, Boolean, DateTime, Text, Integer, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


def _generate_referral_code():
    return secrets.token_urlsafe(6)[:8].upper()


def _generate_api_key():
    """Generate a secure API key with prefix for easy identification."""
    return f"ta_{''.join(secrets.token_hex(24))}"


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Onboarding
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)

    # Referral system
    referral_code: Mapped[str] = mapped_column(String(10), unique=True, default=_generate_referral_code)
    referred_by: Mapped[str | None] = mapped_column(String(36))  # user_id of referrer
    referral_rewards: Mapped[int] = mapped_column(Integer, default=0)  # months of free credited
    referral_reward_claimed: Mapped[bool] = mapped_column(Boolean, default=False)  # referrer already rewarded for this user's upgrade

    # Email preferences
    daily_digest_enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # Relationships
    bots: Mapped[list["Bot"]] = relationship("Bot", back_populates="owner", cascade="all, delete-orphan")
    subscription: Mapped["Subscription"] = relationship("Subscription", back_populates="user", uselist=False, cascade="all, delete-orphan")
    payments: Mapped[list["PaymentHistory"]] = relationship("PaymentHistory", back_populates="user", cascade="all, delete-orphan")
    api_keys: Mapped[list["ApiKey"]] = relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")
    subscription_events: Mapped[list["SubscriptionEvent"]] = relationship("SubscriptionEvent", back_populates="user", cascade="all, delete-orphan")


class ApiKey(Base):
    """API keys for programmatic access (Business/Enterprise plans only)."""
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)  # User-friendly name
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True, default=_generate_api_key)
    key_preview: Mapped[str] = mapped_column(String(12), nullable=False)  # First 8 chars for display
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    
    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="api_keys")
