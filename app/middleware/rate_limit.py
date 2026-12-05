"""Simple in-memory rate limiter for auth endpoints."""
from collections import defaultdict
from datetime import datetime, timedelta
from fastapi import Request, HTTPException
from typing import Callable
import asyncio

# In-memory storage for rate limiting
# Format: {ip: [(timestamp, endpoint), ...]}
_request_log: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
_lock = asyncio.Lock()

# Cleanup old entries periodically
_last_cleanup = datetime.now()


async def _cleanup_old_entries():
    """Remove entries older than 1 hour."""
    global _last_cleanup
    now = datetime.now()
    
    # Only cleanup every 5 minutes
    if now - _last_cleanup < timedelta(minutes=5):
        return
    
    _last_cleanup = now
    cutoff = now - timedelta(hours=1)
    
    for ip in list(_request_log.keys()):
        _request_log[ip] = [(ts, ep) for ts, ep in _request_log[ip] if ts > cutoff]
        if not _request_log[ip]:
            del _request_log[ip]


def rate_limit(max_requests: int = 5, window_seconds: int = 60, per_endpoint: bool = True):
    """
    Rate limiting dependency for FastAPI.
    
    Args:
        max_requests: Maximum requests allowed in the time window
        window_seconds: Time window in seconds
        per_endpoint: If True, limit is per endpoint. If False, shared across all endpoints.
    
    Usage:
        @router.post("/login")
        async def login(request: Request, _: None = Depends(rate_limit(5, 60))):
            ...
    """
    async def rate_limit_dependency(request: Request):
        async with _lock:
            await _cleanup_old_entries()
            
            # Get client IP
            ip = request.headers.get("x-forwarded-for", request.headers.get("x-real-ip", ""))
            if not ip and request.client:
                ip = request.client.host
            if "," in ip:
                ip = ip.split(",")[0].strip()
            
            endpoint = request.url.path if per_endpoint else "__global__"
            now = datetime.now()
            cutoff = now - timedelta(seconds=window_seconds)
            
            # Count recent requests
            recent_requests = [
                (ts, ep) for ts, ep in _request_log[ip]
                if ts > cutoff and (ep == endpoint or not per_endpoint)
            ]
            
            if len(recent_requests) >= max_requests:
                retry_after = window_seconds - (now - recent_requests[0][0]).seconds
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many requests. Try again in {retry_after} seconds.",
                    headers={"Retry-After": str(retry_after)}
                )
            
            # Log this request
            _request_log[ip].append((now, endpoint))
    
    return rate_limit_dependency


# Pre-configured rate limiters for common use cases
auth_rate_limit = rate_limit(max_requests=5, window_seconds=60)  # 5 login attempts per minute
register_rate_limit = rate_limit(max_requests=3, window_seconds=300)  # 3 registrations per 5 minutes
api_rate_limit = rate_limit(max_requests=60, window_seconds=60)  # 60 requests per minute
