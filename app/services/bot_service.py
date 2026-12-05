from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException

from app.models.bot import Bot
from app.models.subscription import Subscription
from app.models.knowledge import KnowledgeChunk
from app.schemas.bot import BotCreate, BotUpdate


async def create_bot(db: AsyncSession, user_id: str, data: BotCreate) -> Bot:
    # Check bots limit
    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    subscription = sub_result.scalar_one_or_none()

    bot_count_result = await db.execute(select(Bot).where(Bot.owner_id == user_id))
    bot_count = len(bot_count_result.scalars().all())

    if subscription and bot_count >= subscription.bots_limit:
        raise HTTPException(
            status_code=403,
            detail=f"Bot limit reached ({subscription.bots_limit}). Upgrade your plan for more bots."
        )

    bot = Bot(
        owner_id=user_id,
        name=data.name,
        description=data.description,
        system_prompt=data.system_prompt,
        model=data.model,
        temperature=data.temperature,
        max_tokens=data.max_tokens,
        kb_only_mode=data.kb_only_mode,
        widget_config=data.widget_config or {
            "primary_color": "#6366f1",
            "title": "Chat with us",
            "subtitle": "We typically reply within minutes",
            "position": "bottom-right",
            "welcome_message": "Hi! How can I help you today?"
        },
        whatsapp_phone_id=data.whatsapp_phone_id,
        whatsapp_api_token=data.whatsapp_api_token,
        whatsapp_verify_token=data.whatsapp_verify_token,
        whatsapp_connected=bool(data.whatsapp_phone_id and data.whatsapp_api_token and data.whatsapp_verify_token),
        webhook_url=data.webhook_url,
        lead_capture_enabled=data.lead_capture_enabled,
    )
    db.add(bot)
    await db.flush()
    return bot


async def get_user_bots(db: AsyncSession, user_id: str) -> list[Bot]:
    result = await db.execute(select(Bot).where(Bot.owner_id == user_id).order_by(Bot.created_at.desc()))
    return list(result.scalars().all())


async def get_bot(db: AsyncSession, bot_id: str, user_id: str | None = None) -> Bot:
    query = select(Bot).where(Bot.id == bot_id)
    if user_id:
        query = query.where(Bot.owner_id == user_id)
    result = await db.execute(query)
    bot = result.scalar_one_or_none()
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    return bot


async def update_bot(db: AsyncSession, bot_id: str, user_id: str, data: BotUpdate) -> Bot:
    bot = await get_bot(db, bot_id, user_id)
    update_data = data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(bot, field, value)

    # Auto-set whatsapp_connected based on whether all required fields are present
    if bot.whatsapp_phone_id and bot.whatsapp_api_token and bot.whatsapp_verify_token:
        bot.whatsapp_connected = True
    elif not bot.whatsapp_phone_id:
        bot.whatsapp_connected = False

    await db.flush()
    return bot


async def delete_bot(db: AsyncSession, bot_id: str, user_id: str) -> None:
    bot = await get_bot(db, bot_id, user_id)
    await db.delete(bot)
    await db.flush()


async def update_knowledge_base(db: AsyncSession, bot_id: str, user_id: str, texts: list[str], append: bool = False) -> Bot:
    bot = await get_bot(db, bot_id, user_id)
    
    # Check knowledge limit
    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    subscription = sub_result.scalar_one_or_none()
    chunks_limit = subscription.knowledge_chunks_limit if subscription else 100
    
    # Count existing chunks (RAG system)
    chunk_result = await db.execute(
        select(func.count(KnowledgeChunk.id))
        .join(Bot, KnowledgeChunk.bot_id == Bot.id)
        .where(Bot.owner_id == user_id)
    )
    existing_chunks = chunk_result.scalar() or 0
    
    # Count existing legacy texts
    existing_texts = len(bot.knowledge_base.get("texts", [])) if bot.knowledge_base else 0
    new_texts = len(texts)
    
    # Calculate total after adding new texts
    if append:
        total_after = existing_chunks + existing_texts + new_texts
    else:
        total_after = existing_chunks + new_texts  # Replacing, not adding
    
    if total_after > chunks_limit:
        raise HTTPException(
            status_code=403,
            detail=f"Knowledge base limit reached ({existing_chunks + existing_texts}/{chunks_limit}). "
                   f"Cannot add {new_texts} more entries. Upgrade your plan for more storage."
        )
    
    if append and bot.knowledge_base and "texts" in bot.knowledge_base:
        existing = list(bot.knowledge_base["texts"])
        existing.extend(texts)
        bot.knowledge_base = {"texts": existing}
    else:
        bot.knowledge_base = {"texts": texts}
    await db.flush()
    return bot


async def delete_knowledge_entry(db: AsyncSession, bot_id: str, user_id: str, index: int) -> Bot:
    bot = await get_bot(db, bot_id, user_id)
    if not bot.knowledge_base or "texts" not in bot.knowledge_base:
        raise HTTPException(status_code=404, detail="No knowledge base entries")
    texts = list(bot.knowledge_base["texts"])
    if index < 0 or index >= len(texts):
        raise HTTPException(status_code=404, detail="Entry not found")
    texts.pop(index)
    bot.knowledge_base = {"texts": texts}
    await db.flush()
    return bot
