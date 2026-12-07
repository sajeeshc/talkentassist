"""
Background scheduler for periodic tasks like daily digest emails.
Uses APScheduler for in-process scheduling.
"""
import asyncio
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.user import User
from app.models.bot import Bot
from app.models.conversation import Conversation, Message
from app.models.lead import Lead
from app.services.email_service import notify_daily_digest
from app.config import get_settings

settings = get_settings()

# APScheduler is optional - gracefully degrade if not installed
try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    SCHEDULER_AVAILABLE = True
except ImportError:
    SCHEDULER_AVAILABLE = False
    AsyncIOScheduler = None
    CronTrigger = None
    IntervalTrigger = None

scheduler = None


async def get_user_daily_stats(db: AsyncSession, user_id: str) -> dict:
    """Get last 24 hours stats for a user's bots."""
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    
    # Get user's bot IDs
    bots_result = await db.execute(
        select(Bot.id).where(Bot.owner_id == user_id)
    )
    bot_ids = [row[0] for row in bots_result.fetchall()]
    
    if not bot_ids:
        return {"conversations": 0, "messages": 0, "leads": 0, "handoffs": 0}
    
    # Count conversations in last 24h
    conv_result = await db.execute(
        select(func.count(Conversation.id))
        .where(Conversation.bot_id.in_(bot_ids))
        .where(Conversation.created_at >= yesterday)
    )
    conversations = conv_result.scalar() or 0
    
    # Count messages in last 24h
    msg_result = await db.execute(
        select(func.count(Message.id))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.bot_id.in_(bot_ids))
        .where(Message.created_at >= yesterday)
    )
    messages = msg_result.scalar() or 0
    
    # Count leads in last 24h
    leads_result = await db.execute(
        select(func.count(Lead.id))
        .where(Lead.bot_id.in_(bot_ids))
        .where(Lead.created_at >= yesterday)
    )
    leads = leads_result.scalar() or 0
    
    # Count handoffs in last 24h
    handoffs_result = await db.execute(
        select(func.count(Conversation.id))
        .where(Conversation.bot_id.in_(bot_ids))
        .where(Conversation.status == "agent")
        .where(Conversation.created_at >= yesterday)
    )
    handoffs = handoffs_result.scalar() or 0
    
    return {
        "conversations": conversations,
        "messages": messages,
        "leads": leads,
        "handoffs": handoffs,
    }


async def send_daily_digests():
    """Send daily digest emails to all users who have it enabled."""
    print(f"[SCHEDULER] Starting daily digest job at {datetime.now(timezone.utc)}")
    
    async with async_session() as db:
        # Get all users with daily digest enabled
        result = await db.execute(
            select(User).where(
                User.daily_digest_enabled == True,
                User.is_active == True
            )
        )
        users = result.scalars().all()
        
        sent = 0
        for user in users:
            try:
                stats = await get_user_daily_stats(db, user.id)
                # Only send if there's some activity
                if stats["conversations"] > 0 or stats["leads"] > 0:
                    notify_daily_digest(user.email, stats)
                    sent += 1
            except Exception as e:
                print(f"[SCHEDULER] Failed to send digest to {user.email}: {e}")
        
        print(f"[SCHEDULER] Daily digest complete. Sent {sent} emails to {len(users)} eligible users.")
        return {"eligible_users": len(users), "sent": sent}


async def run_scheduled_broadcasts():
    """Dispatch any WhatsApp broadcasts whose scheduled_at has arrived."""
    try:
        from app.routers.broadcasts import dispatch_due_broadcasts
        count = await dispatch_due_broadcasts()
        if count:
            print(f"[SCHEDULER] Dispatched {count} scheduled WhatsApp broadcast(s).")
    except Exception as e:
        print(f"[SCHEDULER] Scheduled broadcast check failed: {e}")


def start_scheduler():
    """Start the background scheduler."""
    global scheduler
    
    if not SCHEDULER_AVAILABLE:
        print("[SCHEDULER] APScheduler not installed. Daily digest will not run automatically.")
        print("[SCHEDULER] Install with: pip install apscheduler")
        return
    
    if scheduler is not None:
        return  # Already started
    
    scheduler = AsyncIOScheduler()
    
    # Schedule daily digest at 9:00 AM UTC every day
    scheduler.add_job(
        send_daily_digests,
        CronTrigger(hour=9, minute=0),
        id="daily_digest",
        name="Send daily digest emails",
        replace_existing=True,
    )

    # Check for due scheduled WhatsApp broadcasts every 30 seconds
    scheduler.add_job(
        run_scheduled_broadcasts,
        IntervalTrigger(seconds=30),
        id="scheduled_broadcasts",
        name="Dispatch scheduled WhatsApp broadcasts",
        max_instances=1,
        replace_existing=True,
    )

    scheduler.start()
    print("[SCHEDULER] Background scheduler started. Daily digest will run at 09:00 UTC.")


def stop_scheduler():
    """Stop the background scheduler."""
    global scheduler
    if scheduler:
        scheduler.shutdown(wait=False)
        scheduler = None
        print("[SCHEDULER] Background scheduler stopped.")
