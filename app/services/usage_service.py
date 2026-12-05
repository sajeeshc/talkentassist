from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bot import Bot
from app.models.conversation import Conversation, Message
from app.models.subscription import Subscription
from app.models.knowledge import KnowledgeChunk
from app.models.lead import Lead


async def get_usage_stats(db: AsyncSession, user_id: str) -> dict:
    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    subscription = sub_result.scalar_one_or_none()

    bot_result = await db.execute(select(func.count(Bot.id)).where(Bot.owner_id == user_id))
    bots_used = bot_result.scalar() or 0

    # Count knowledge chunks across all user's bots
    chunk_result = await db.execute(
        select(func.count(KnowledgeChunk.id))
        .join(Bot, KnowledgeChunk.bot_id == Bot.id)
        .where(Bot.owner_id == user_id)
    )
    knowledge_chunks_used = chunk_result.scalar() or 0

    messages_used = subscription.messages_used if subscription else 0
    messages_limit = subscription.messages_limit if subscription else 500
    bots_limit = subscription.bots_limit if subscription else 1
    knowledge_chunks_limit = subscription.knowledge_chunks_limit if subscription else 100

    return {
        "messages_used": messages_used,
        "messages_limit": messages_limit,
        "bots_used": bots_used,
        "bots_limit": bots_limit,
        "knowledge_chunks_used": knowledge_chunks_used,
        "knowledge_chunks_limit": knowledge_chunks_limit,
        "usage_percentage": round((messages_used / messages_limit * 100) if messages_limit > 0 else 0, 1),
        "knowledge_percentage": round((knowledge_chunks_used / knowledge_chunks_limit * 100) if knowledge_chunks_limit > 0 else 0, 1),
    }


async def get_analytics(db: AsyncSession, user_id: str) -> dict:
    # Get user's bot IDs
    bot_result = await db.execute(select(Bot.id).where(Bot.owner_id == user_id))
    bot_ids = [r[0] for r in bot_result.all()]

    if not bot_ids:
        return {
            "total_conversations": 0,
            "total_messages": 0,
            "messages_today": 0,
            "active_sessions": 0,
            "leads_captured": 0,
            "top_bots": [],
            "daily_messages": [],
            "daily_conversations": [],
            "recent_leads": [],
        }

    # Total conversations
    conv_result = await db.execute(
        select(func.count(Conversation.id)).where(Conversation.bot_id.in_(bot_ids))
    )
    total_conversations = conv_result.scalar() or 0

    # Total messages
    msg_result = await db.execute(
        select(func.count(Message.id))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.bot_id.in_(bot_ids))
    )
    total_messages = msg_result.scalar() or 0

    # Messages today
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    today_result = await db.execute(
        select(func.count(Message.id))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.bot_id.in_(bot_ids), Message.created_at >= today)
    )
    messages_today = today_result.scalar() or 0

    # Active sessions (last 24 hours)
    yesterday = datetime.now(timezone.utc) - timedelta(hours=24)
    active_result = await db.execute(
        select(func.count(Conversation.id))
        .where(Conversation.bot_id.in_(bot_ids), Conversation.updated_at >= yesterday)
    )
    active_sessions = active_result.scalar() or 0

    # Top bots by message count
    top_bots_result = await db.execute(
        select(Bot.name, func.count(Message.id).label("msg_count"))
        .join(Conversation, Bot.id == Conversation.bot_id)
        .join(Message, Conversation.id == Message.conversation_id)
        .where(Bot.id.in_(bot_ids))
        .group_by(Bot.id, Bot.name)
        .order_by(func.count(Message.id).desc())
        .limit(5)
    )
    top_bots = [{"name": r[0], "messages": r[1]} for r in top_bots_result.all()]

    # Daily messages (last 30 days)
    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
    daily_result = await db.execute(
        select(
            func.date(Message.created_at).label("date"),
            func.count(Message.id).label("count"),
        )
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.bot_id.in_(bot_ids), Message.created_at >= thirty_days_ago)
        .group_by(func.date(Message.created_at))
        .order_by(func.date(Message.created_at))
    )
    daily_messages = [{"date": str(r[0]), "count": r[1]} for r in daily_result.all()]

    # Daily conversations (last 14 days)
    fourteen_days_ago = datetime.now(timezone.utc) - timedelta(days=14)
    daily_conv_result = await db.execute(
        select(
            func.date(Conversation.created_at).label("date"),
            func.count(Conversation.id).label("count"),
        )
        .where(Conversation.bot_id.in_(bot_ids), Conversation.created_at >= fourteen_days_ago)
        .group_by(func.date(Conversation.created_at))
        .order_by(func.date(Conversation.created_at))
    )
    daily_conversations = [{"date": str(r[0]), "count": r[1]} for r in daily_conv_result.all()]

    # Total leads captured
    leads_result = await db.execute(
        select(func.count(Lead.id)).where(Lead.bot_id.in_(bot_ids))
    )
    leads_captured = leads_result.scalar() or 0

    # Recent leads (last 10)
    recent_leads_result = await db.execute(
        select(Lead)
        .where(Lead.bot_id.in_(bot_ids))
        .order_by(Lead.created_at.desc())
        .limit(10)
    )
    recent_leads = [
        {
            "id": lead.id,
            "name": lead.name,
            "email": lead.email,
            "phone": lead.phone,
            "company": lead.company,
            "created_at": lead.created_at.isoformat() if lead.created_at else None,
            "status": lead.status,
        }
        for lead in recent_leads_result.scalars().all()
    ]

    return {
        "total_conversations": total_conversations,
        "total_messages": total_messages,
        "messages_today": messages_today,
        "active_sessions": active_sessions,
        "leads_captured": leads_captured,
        "top_bots": top_bots,
        "daily_messages": daily_messages,
        "daily_conversations": daily_conversations,
        "recent_leads": recent_leads,
    }
