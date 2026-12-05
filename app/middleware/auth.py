from fastapi import Depends, HTTPException, Security, Header
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timezone
from typing import Optional

from app.database import get_db
from app.services.auth_service import decode_access_token, get_user_by_id
from app.models.user import User, ApiKey

security = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Security(security),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Authenticate user via JWT token (Authorization header) or API key (X-API-Key header).
    API keys are only valid for Business/Enterprise plans.
    """
    
    # First try API key authentication
    if x_api_key:
        result = await db.execute(
            select(ApiKey).where(ApiKey.key == x_api_key, ApiKey.is_active == True)
        )
        api_key = result.scalar_one_or_none()
        
        if not api_key:
            raise HTTPException(status_code=401, detail="Invalid API key")
        
        # Get the user
        user = await get_user_by_id(db, api_key.user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        
        # Verify user has Business or Enterprise plan
        if user.subscription and user.subscription.plan not in ("business", "enterprise"):
            raise HTTPException(
                status_code=403, 
                detail="API keys require Business or Enterprise plan"
            )
        
        # Update last used timestamp
        api_key.last_used_at = datetime.now(timezone.utc)
        await db.flush()
        
        return user
    
    # Fall back to JWT authentication
    if not credentials:
        raise HTTPException(status_code=401, detail="Authentication required")
    
    token = credentials.credentials
    user_id = decode_access_token(token)
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return await get_user_by_id(db, user_id)


async def get_current_user_optional(
    credentials: HTTPAuthorizationCredentials = Security(security),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """Optional authentication - returns None if not authenticated."""
    try:
        return await get_current_user(credentials, x_api_key, db)
    except HTTPException:
        return None
