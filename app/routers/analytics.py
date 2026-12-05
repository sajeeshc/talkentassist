from fastapi import APIRouter, Depends, Request, Header, HTTPException
import secrets as _secrets
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel

from app.database import get_db, async_session
from app.schemas.subscription import UsageStats, AnalyticsResponse
from app.services.usage_service import get_usage_stats, get_analytics
from app.middleware.auth import get_current_user
from app.middleware.page_view import parse_user_agent
from app.models.user import User
from app.models.page_view import PageView
from app.config import get_settings

router = APIRouter(prefix="/api/analytics", tags=["Analytics"])
settings = get_settings()


class TrackPageView(BaseModel):
    path: str


@router.post("/track")
async def track_page_view(body: TrackPageView, request: Request):
    """Client-side page view tracking for SPA navigation."""
    try:
        ua = request.headers.get("user-agent", "")
        ua_info = parse_user_agent(ua)
        ip = request.headers.get("x-forwarded-for", request.headers.get("x-real-ip", request.client.host or ""))
        if "," in ip:
            ip = ip.split(",")[0].strip()
        async with async_session() as session:
            pv = PageView(
                path=body.path,
                ip_address=ip,
                user_agent=ua,
                referer=request.headers.get("referer", ""),
                device_type=ua_info["device_type"],
                browser=ua_info["browser"],
                os=ua_info["os"],
            )
            session.add(pv)
            await session.commit()
    except Exception:
        pass
    return {"ok": True}


@router.get("/usage", response_model=UsageStats)
async def usage(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_usage_stats(db, user.id)


@router.get("/dashboard", response_model=AnalyticsResponse)
async def dashboard(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_analytics(db, user.id)


@router.post("/cron/daily-digest", include_in_schema=False)
async def run_daily_digest(x_cron_secret: str | None = Header(default=None)):
    """External-cron trigger for the daily digest, so it fires reliably even when
    the in-process scheduler misses its window (e.g. free-tier dyno spun down)."""
    if not settings.cron_secret:
        raise HTTPException(status_code=503, detail="Cron trigger not configured (set CRON_SECRET)")
    if not x_cron_secret or not _secrets.compare_digest(x_cron_secret, settings.cron_secret):
        raise HTTPException(status_code=403, detail="Invalid cron secret")
    from app.services.scheduler_service import send_daily_digests
    result = await send_daily_digests()
    return {"status": "ok", **(result or {})}

