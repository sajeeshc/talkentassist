import secrets
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, desc, text
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone, timedelta

from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.bot import Bot
from app.models.conversation import Conversation, Message
from app.models.subscription import Subscription
from app.models.page_view import PageView
from app.config import get_settings

router = APIRouter(prefix="/api/admin", tags=["Admin"])


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# ---- Bootstrap: promote first user to admin using SECRET_KEY ----
@router.post("/setup")
async def setup_admin(
    db: AsyncSession = Depends(get_db),
    secret: str = Query(...),
    email: str = Query(...),
):
    cfg = get_settings()
    if cfg.app_env == "production":
        raise HTTPException(status_code=403, detail="Admin setup endpoint is disabled in production")
    if not secrets.compare_digest(secret, cfg.secret_key):
        raise HTTPException(status_code=403, detail="Invalid secret")
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_admin = True
    await db.flush()
    return {"detail": f"{email} is now an admin"}


# ---- Dashboard Stats ----
@router.get("/stats")
async def admin_stats(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    total_users = (await db.execute(select(func.count(User.id)))).scalar() or 0
    total_bots = (await db.execute(select(func.count(Bot.id)))).scalar() or 0
    total_conversations = (await db.execute(select(func.count(Conversation.id)))).scalar() or 0
    total_messages = (await db.execute(select(func.count(Message.id)))).scalar() or 0

    users_today = (await db.execute(
        select(func.count(User.id)).where(User.created_at >= today)
    )).scalar() or 0

    users_this_week = (await db.execute(
        select(func.count(User.id)).where(User.created_at >= week_ago)
    )).scalar() or 0

    page_views_today = (await db.execute(
        select(func.count(PageView.id)).where(PageView.created_at >= today)
    )).scalar() or 0

    page_views_week = (await db.execute(
        select(func.count(PageView.id)).where(PageView.created_at >= week_ago)
    )).scalar() or 0

    page_views_month = (await db.execute(
        select(func.count(PageView.id)).where(PageView.created_at >= month_ago)
    )).scalar() or 0

    # Plan distribution
    plan_result = await db.execute(
        select(Subscription.plan, func.count(Subscription.id)).group_by(Subscription.plan)
    )
    plan_distribution = {row[0]: row[1] for row in plan_result.all()}

    return {
        "total_users": total_users,
        "total_bots": total_bots,
        "total_conversations": total_conversations,
        "total_messages": total_messages,
        "users_today": users_today,
        "users_this_week": users_this_week,
        "page_views_today": page_views_today,
        "page_views_week": page_views_week,
        "page_views_month": page_views_month,
        "plan_distribution": plan_distribution,
    }


# ---- Customers ----
@router.get("/customers")
async def list_customers(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
):
    offset = (page - 1) * limit

    total = (await db.execute(select(func.count(User.id)))).scalar() or 0

    result = await db.execute(
        select(User).order_by(desc(User.created_at)).offset(offset).limit(limit)
    )
    users = result.scalars().all()

    customers = []
    for u in users:
        # Get bot count
        bot_count = (await db.execute(
            select(func.count(Bot.id)).where(Bot.owner_id == u.id)
        )).scalar() or 0

        # Get subscription
        sub = (await db.execute(
            select(Subscription).where(Subscription.user_id == u.id)
        )).scalar_one_or_none()

        customers.append({
            "id": u.id,
            "email": u.email,
            "company_name": u.company_name,
            "is_active": u.is_active,
            "is_admin": u.is_admin,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "bot_count": bot_count,
            "plan": sub.plan if sub else "none",
            "messages_used": sub.messages_used if sub else 0,
            "messages_limit": sub.messages_limit if sub else 0,
        })

    return {"total": total, "page": page, "limit": limit, "customers": customers}


# ---- Customer Detail ----
@router.get("/customers/{user_id}")
async def customer_detail(
    user_id: str,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    bots_result = await db.execute(select(Bot).where(Bot.owner_id == user_id))
    bots = bots_result.scalars().all()

    sub = (await db.execute(
        select(Subscription).where(Subscription.user_id == user_id)
    )).scalar_one_or_none()

    conv_count = (await db.execute(
        select(func.count(Conversation.id)).where(
            Conversation.bot_id.in_(select(Bot.id).where(Bot.owner_id == user_id))
        )
    )).scalar() or 0

    return {
        "id": user.id,
        "email": user.email,
        "company_name": user.company_name,
        "is_active": user.is_active,
        "is_admin": user.is_admin,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "plan": sub.plan if sub else "none",
        "messages_used": sub.messages_used if sub else 0,
        "messages_limit": sub.messages_limit if sub else 0,
        "bots_used": sub.bots_used if sub else 0,
        "bots_limit": sub.bots_limit if sub else 0,
        "knowledge_chunks_limit": sub.knowledge_chunks_limit if sub else 100,
        "total_conversations": conv_count,
        "bots": [
            {
                "id": b.id,
                "name": b.name,
                "model": b.model,
                "whatsapp_connected": b.whatsapp_connected,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in bots
        ],
    }


# ---- Page Views ----
@router.get("/page-views")
async def list_page_views(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    path: str | None = None,
):
    offset = (page - 1) * limit
    query = select(PageView).order_by(desc(PageView.created_at))

    count_query = select(func.count(PageView.id))

    if path:
        query = query.where(PageView.path.contains(path))
        count_query = count_query.where(PageView.path.contains(path))

    total = (await db.execute(count_query)).scalar() or 0
    result = await db.execute(query.offset(offset).limit(limit))
    views = result.scalars().all()

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "views": [
            {
                "id": v.id,
                "path": v.path,
                "hostname": v.hostname,
                "ip_address": v.ip_address,
                "country": v.country,
                "city": v.city,
                "device_type": v.device_type,
                "browser": v.browser,
                "os": v.os,
                "referer": v.referer,
                "user_agent": v.user_agent,
                "status_code": v.status_code,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in views
        ],
    }


# ---- Page View Analytics ----
@router.get("/page-views/analytics")
async def page_view_analytics(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    days: int = Query(7, ge=1, le=90),
):
    since = datetime.now(timezone.utc) - timedelta(days=days)

    # Top pages
    top_pages = (await db.execute(
        select(PageView.path, func.count(PageView.id).label("views"))
        .where(PageView.created_at >= since)
        .group_by(PageView.path)
        .order_by(desc("views"))
        .limit(20)
    )).all()

    # Unique visitors (by IP)
    unique_ips = (await db.execute(
        select(func.count(func.distinct(PageView.ip_address)))
        .where(PageView.created_at >= since)
    )).scalar() or 0

    # Browser breakdown
    browsers = (await db.execute(
        select(PageView.browser, func.count(PageView.id).label("count"))
        .where(PageView.created_at >= since)
        .group_by(PageView.browser)
        .order_by(desc("count"))
    )).all()

    # Device breakdown
    devices = (await db.execute(
        select(PageView.device_type, func.count(PageView.id).label("count"))
        .where(PageView.created_at >= since)
        .group_by(PageView.device_type)
        .order_by(desc("count"))
    )).all()

    # OS breakdown
    os_stats = (await db.execute(
        select(PageView.os, func.count(PageView.id).label("count"))
        .where(PageView.created_at >= since)
        .group_by(PageView.os)
        .order_by(desc("count"))
    )).all()

    # Top referers
    referers = (await db.execute(
        select(PageView.referer, func.count(PageView.id).label("count"))
        .where(PageView.created_at >= since, PageView.referer.isnot(None))
        .group_by(PageView.referer)
        .order_by(desc("count"))
        .limit(10)
    )).all()

    return {
        "days": days,
        "unique_visitors": unique_ips,
        "top_pages": [{"path": p, "views": v} for p, v in top_pages],
        "browsers": [{"name": n or "Unknown", "count": c} for n, c in browsers],
        "devices": [{"type": t or "Unknown", "count": c} for t, c in devices],
        "os": [{"name": n or "Unknown", "count": c} for n, c in os_stats],
        "top_referers": [{"url": u, "count": c} for u, c in referers],
    }


# ---- Purge asset page views ----
@router.delete("/page-views/purge-assets")
async def purge_asset_views(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import delete, or_
    stmt = delete(PageView).where(
        or_(
            PageView.path.like("%.js"),
            PageView.path.like("%.css"),
            PageView.path.like("%.png"),
            PageView.path.like("%.jpg"),
            PageView.path.like("%.ico"),
            PageView.path.like("%.svg"),
            PageView.path.like("%.woff%"),
            PageView.path.like("%.ttf"),
            PageView.path.like("%.map"),
        )
    )
    result = await db.execute(stmt)
    await db.flush()
    return {"deleted": result.rowcount}


# ---- Toggle User Active ----
@router.post("/customers/{user_id}/toggle-active")
async def toggle_user_active(
    user_id: str,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_active = not user.is_active
    await db.flush()
    return {"id": user.id, "email": user.email, "is_active": user.is_active}


# ---- Make Admin ----
@router.post("/customers/{user_id}/make-admin")
async def make_admin(
    user_id: str,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_admin = True
    await db.flush()
    return {"id": user.id, "email": user.email, "is_admin": True}


# ---- Trigger Daily Digest (for testing) ----
@router.post("/trigger-daily-digest")
async def trigger_daily_digest(
    admin: User = Depends(require_admin),
):
    """Manually trigger the daily digest job (admin only)."""
    from app.services.scheduler_service import send_daily_digests
    import asyncio
    asyncio.create_task(send_daily_digests())
    return {"status": "triggered", "message": "Daily digest job started in background"}
