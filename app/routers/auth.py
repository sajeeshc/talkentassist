from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from typing import Optional
from datetime import datetime

from app.database import get_db
from app.schemas.user import UserRegister, UserLogin, TokenResponse, UserResponse, UserSettingsUpdate
from app.services.auth_service import register_user, authenticate_user, create_access_token
from app.middleware.auth import get_current_user
from app.middleware.rate_limit import auth_rate_limit, register_rate_limit
from app.models.user import User, ApiKey

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


# API Key Schemas
class ApiKeyCreate(BaseModel):
    name: str


class ApiKeyResponse(BaseModel):
    id: str
    name: str
    key_preview: str
    is_active: bool
    last_used_at: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True


class ApiKeyCreatedResponse(ApiKeyResponse):
    """Response when creating a new API key - includes full key (only shown once)."""
    key: str


@router.post("/register", response_model=TokenResponse)
async def register(
    data: UserRegister,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _rate_limit: None = Depends(register_rate_limit),
):
    user = await register_user(db, data.email, data.password, data.company_name)

    # Apply referral code if provided
    if data.referral_code:
        from sqlalchemy import select as sa_select
        code = data.referral_code.strip().upper()
        ref_result = await db.execute(sa_select(User).where(User.referral_code == code))
        referrer = ref_result.scalar_one_or_none()
        if referrer and referrer.id != user.id:
            user.referred_by = referrer.id
            # Give new user 200 bonus messages
            from app.models.subscription import Subscription
            sub_result = await db.execute(sa_select(Subscription).where(Subscription.user_id == user.id))
            user_sub = sub_result.scalar_one_or_none()
            if user_sub:
                user_sub.messages_limit += 200
            await db.flush()

    token = create_access_token(user.id)
    return TokenResponse(
        access_token=token,
        user=UserResponse.model_validate(user),
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    data: UserLogin,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _rate_limit: None = Depends(auth_rate_limit),
):
    user = await authenticate_user(db, data.email, data.password)
    token = create_access_token(user.id)
    return TokenResponse(
        access_token=token,
        user=UserResponse.model_validate(user),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)):
    return UserResponse.model_validate(user)


@router.patch("/settings", response_model=UserResponse)
async def update_settings(
    data: UserSettingsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update user settings like email preferences."""
    if data.daily_digest_enabled is not None:
        user.daily_digest_enabled = data.daily_digest_enabled
    if data.company_name is not None:
        user.company_name = data.company_name
    await db.commit()
    return UserResponse.model_validate(user)


# ============ API Key Management ============

@router.get("/api-keys", response_model=list[ApiKeyResponse])
async def list_api_keys(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List all API keys for the current user."""
    # Check plan
    if not user.subscription or user.subscription.plan not in ("business", "enterprise"):
        raise HTTPException(
            status_code=403,
            detail="API keys require Business or Enterprise plan"
        )
    
    result = await db.execute(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.created_at.desc())
    )
    return result.scalars().all()


@router.post("/api-keys", response_model=ApiKeyCreatedResponse)
async def create_api_key(
    data: ApiKeyCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Create a new API key. The full key is only returned once - save it securely!
    Requires Business or Enterprise plan.
    """
    # Check plan
    if not user.subscription or user.subscription.plan not in ("business", "enterprise"):
        raise HTTPException(
            status_code=403,
            detail="API keys require Business or Enterprise plan"
        )
    
    # Limit number of API keys per user
    result = await db.execute(
        select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.is_active == True)
    )
    existing_keys = result.scalars().all()
    
    max_keys = 10 if user.subscription.plan == "enterprise" else 3
    if len(existing_keys) >= max_keys:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {max_keys} active API keys allowed for {user.subscription.plan} plan"
        )
    
    # Create the key
    api_key = ApiKey(
        user_id=user.id,
        name=data.name[:100],  # Limit name length
    )
    # Set key_preview before adding to DB
    api_key.key_preview = api_key.key[:8] + "..."
    
    db.add(api_key)
    await db.flush()
    await db.refresh(api_key)
    
    # Return full key (only time it's visible)
    return ApiKeyCreatedResponse(
        id=api_key.id,
        name=api_key.name,
        key=api_key.key,
        key_preview=api_key.key_preview,
        is_active=api_key.is_active,
        last_used_at=api_key.last_used_at,
        created_at=api_key.created_at
    )


@router.delete("/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Revoke (deactivate) an API key."""
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id)
    )
    api_key = result.scalar_one_or_none()
    
    if not api_key:
        raise HTTPException(status_code=404, detail="API key not found")
    
    api_key.is_active = False
    await db.flush()
    
    return {"message": "API key revoked successfully"}


# Contact Form Schema
class ContactFormData(BaseModel):
    name: str
    email: str
    subject: str
    message: str


@router.post("/contact")
async def submit_contact_form(data: ContactFormData):
    """Handle contact form submissions from the landing page."""
    from app.services.email_service import notify_contact_form, is_email_configured
    
    if not is_email_configured():
        raise HTTPException(status_code=503, detail="Email service not configured")
    
    notify_contact_form({
        "name": data.name,
        "email": data.email,
        "subject": data.subject,
        "message": data.message,
    })
    
    return {"message": "Message sent successfully"}
