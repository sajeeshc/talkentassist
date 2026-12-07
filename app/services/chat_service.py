import uuid
import re
from datetime import datetime, timezone
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi import HTTPException

from app.models.bot import Bot
from app.models.conversation import Conversation, Message
from app.models.subscription import Subscription
from app.services.ai_service import generate_response, search_knowledge_base

# Patterns that indicate a user wants to talk to a human (fast first-pass)
HANDOFF_PATTERNS = [
    r'\btalk\s+to\s+(a\s+|an\s+)?(human|person|agent|someone|representative|support|manager|operator)\b',
    r'\b(connect|transfer)\s+(me\s+)?(to|with)?\s*(a\s+|an\s+)?(human|person|agent|someone|representative|support|manager|operator)\b',
    r'\b(speak|chat)\s+(to|with)\s+(a\s+|an\s+)?(human|person|agent|someone|representative|support|manager|operator)\b',
    r'\bi\s+(need|want)\s+(a\s+|an\s+)?(human|real\s+person|agent|support|manager|operator)\b',
    r'\b(real|live)\s+(person|agent|human|support|chat)\b',
    r'\bhuman\s+(agent|support|help)\b',
    r'\bcustomer\s+(service|support|care)\b',
    r'\b(get|give)\s+(me\s+)?(a\s+|an\s+)?(human|agent|manager|operator|representative)\b',
    r'\b(need|want)\s+(to\s+)?(talk|speak|chat)\s+(to|with)\s+(a\s+|an\s+)?(human|person|agent|someone|representative)\b',
    r'\boperator\b',
    r'\bagent\s+please\b',
    r'\bhuman\s+please\b',
]

# Handoff instruction appended to system prompt so AI can detect intent semantically
HANDOFF_SYSTEM_INSTRUCTION = """

IMPORTANT: If the user expresses any desire to speak with a real person, human agent, customer support representative, or wants to be transferred/connected to someone (in any language or phrasing), you MUST include the exact token [HANDOFF] at the very beginning of your response, followed by a friendly message letting them know you're connecting them. Examples of when to include [HANDOFF]: "can I talk to your team", "I want a real person", "connect me to support", "this bot can't help me, get me someone", "is there a human I can chat with", etc."""


def detect_handoff_intent(message: str) -> bool:
    """Fast regex check for obvious handoff phrases."""
    msg_lower = message.lower().strip()
    for pattern in HANDOFF_PATTERNS:
        if re.search(pattern, msg_lower):
            return True
    return False


def check_ai_handoff_signal(reply: str) -> tuple[bool, str]:
    """Check if the AI response contains [HANDOFF] signal. Returns (is_handoff, cleaned_reply)."""
    if "[HANDOFF]" in reply:
        cleaned = reply.replace("[HANDOFF]", "").strip()
        return True, cleaned
    return False, reply


async def process_chat(
    db: AsyncSession,
    bot_id: str,
    message: str,
    session_id: str | None = None,
    channel: str = "web",
    visitor_name: str | None = None,
    visitor_email: str | None = None,
    language: str | None = None,
) -> dict:
    """Process a chat message and return AI response."""

    # ---- Phase 1: Read all data from DB ----
    result = await db.execute(select(Bot).where(Bot.id == bot_id))
    bot = result.scalar_one_or_none()
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    bot_system_prompt = bot.system_prompt
    bot_model = bot.model
    bot_temperature = bot.temperature
    bot_max_tokens = bot.max_tokens
    bot_knowledge_base = bot.knowledge_base
    bot_kb_only_mode = bot.kb_only_mode
    bot_owner_id = bot.owner_id

    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == bot_owner_id))
    subscription = sub_result.scalar_one_or_none()
    if subscription and subscription.messages_used >= subscription.messages_limit:
        raise HTTPException(status_code=429, detail="Monthly message limit reached. Please upgrade your plan.")

    if not session_id:
        session_id = str(uuid.uuid4())

    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.bot_id == bot_id, Conversation.session_id == session_id)
    )
    conversation = result.scalar_one_or_none()

    if not conversation:
        conversation = Conversation(
            bot_id=bot_id,
            session_id=session_id,
            channel=channel,
            visitor_name=visitor_name,
            visitor_email=visitor_email,
        )
        db.add(conversation)
        await db.flush()
        msg_history = []
    else:
        msg_history = [{"role": m.role, "content": m.content} for m in conversation.messages[-20:]]

    conversation_id = conversation.id
    conversation_status = getattr(conversation, 'status', 'bot') or 'bot'

    # If conversation is in agent mode, don't process with AI — just save the message
    if conversation_status in ("waiting", "agent"):
        db.add(Message(conversation_id=conversation_id, role="user", content=message, tokens_used=0))
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(updated_at=datetime.now(timezone.utc))
        )
        await db.flush()
        # Notify agent via WebSocket
        from app.routers.livechat import manager
        agent_id = getattr(conversation, 'agent_id', None)
        target_id = agent_id or bot_owner_id
        await manager.send_to_agent(target_id, {
            "type": "visitor_message",
            "session_id": session_id,
            "conversation_id": conversation_id,
            "content": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return {
            "reply": "",
            "session_id": session_id,
            "tokens_used": 0,
            "status": conversation_status,
            "handoff": True,
        }

    # Detect handoff intent
    if detect_handoff_intent(message):
        db.add(Message(conversation_id=conversation_id, role="user", content=message, tokens_used=0))
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(status="waiting", handoff_reason="Visitor requested human agent", updated_at=datetime.now(timezone.utc))
        )
        handoff_reply = "I'm connecting you with a team member now. They'll be with you shortly!"
        db.add(Message(conversation_id=conversation_id, role="assistant", content=handoff_reply, tokens_used=0))
        await db.flush()
        # Notify bot owner via WebSocket (best-effort, don't fail if agent not connected)
        try:
            from app.routers.livechat import manager
            await manager.send_to_agent(bot_owner_id, {
                "type": "handoff_request",
                "conversation_id": conversation_id,
                "session_id": session_id,
                "visitor_name": conversation.visitor_name or "Visitor",
                "reason": "Visitor requested human agent",
            })
        except Exception:
            pass
        return {
            "reply": handoff_reply,
            "session_id": session_id,
            "tokens_used": 0,
            "status": "waiting",
            "handoff": True,
        }

    history = msg_history + [{"role": "user", "content": message}]

    # Build a search query that includes context from recent conversation for short/ambiguous messages
    search_query = message
    if len(message.split()) <= 3 and msg_history:
        # For short messages like "yes", "tell me more", include the last assistant message as context
        recent_context = [m["content"] for m in msg_history[-2:] if m["role"] == "assistant"]
        if recent_context:
            search_query = f"{recent_context[-1]} {message}"

    knowledge_context = await search_knowledge_base(bot_knowledge_base, search_query, bot_id=bot_id, db=db)

    # If KB-only mode and no relevant knowledge found, return a polite refusal
    # But allow follow-ups in an existing conversation (KB context was used earlier)
    if bot_kb_only_mode and not knowledge_context and not msg_history:
        reply = "That's outside my area of expertise. I'm here to help with questions about our products and services — feel free to ask me anything about what we do!"
        tokens_used = 0
    else:
        # Enhance system prompt for KB-only mode
        effective_prompt = bot_system_prompt
        if bot_kb_only_mode:
            effective_prompt = "You are a helpful assistant that answers questions based on the provided knowledge base. Always provide detailed answers using the knowledge base content. Do not refuse to answer if relevant knowledge base content is available."

        # Append handoff detection instruction to system prompt
        effective_prompt += HANDOFF_SYSTEM_INSTRUCTION

        # Multilingual: instruct AI to respond in visitor's language
        if language:
            lang_code = language.split("-")[0].strip().lower()
            if lang_code and lang_code != "en":
                effective_prompt += f"\n\nIMPORTANT: The visitor's browser language is '{language}'. Respond in that language. If the visitor writes in a different language, respond in the language they are writing in."
            else:
                effective_prompt += "\n\nIf the visitor writes in a language other than English, respond in the same language they are using."
        else:
            effective_prompt += "\n\nIf the visitor writes in a language other than English, respond in the same language they are using."

        # ---- Phase 2: Call OpenAI (long async operation) ----
        reply, tokens_used = await generate_response(
            messages=history,
            system_prompt=effective_prompt,
            model=bot_model,
            temperature=bot_temperature,
            max_tokens=bot_max_tokens,
            knowledge_context=knowledge_context,
        )

        # Check if AI detected handoff intent
        ai_handoff, reply = check_ai_handoff_signal(reply)
        if ai_handoff:
            db.add(Message(conversation_id=conversation_id, role="user", content=message, tokens_used=0))
            handoff_reply = reply or "I'm connecting you with a team member now. They'll be with you shortly!"
            db.add(Message(conversation_id=conversation_id, role="assistant", content=handoff_reply, tokens_used=tokens_used))
            await db.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(status="waiting", handoff_reason="AI detected handoff intent", updated_at=datetime.now(timezone.utc))
            )
            await db.flush()
            try:
                from app.routers.livechat import manager
                await manager.send_to_agent(bot_owner_id, {
                    "type": "handoff_request",
                    "conversation_id": conversation_id,
                    "session_id": session_id,
                    "visitor_name": conversation.visitor_name or "Visitor",
                    "reason": "AI detected handoff intent",
                })
            except Exception:
                pass
            return {
                "reply": handoff_reply,
                "session_id": session_id,
                "tokens_used": tokens_used,
                "status": "waiting",
                "handoff": True,
            }

    # ---- Phase 3: Write results using the same session with raw SQL updates ----
    db.add(Message(conversation_id=conversation_id, role="user", content=message, tokens_used=0))
    db.add(Message(conversation_id=conversation_id, role="assistant", content=reply, tokens_used=tokens_used))

    if subscription:
        await db.execute(
            update(Subscription)
            .where(Subscription.user_id == bot_owner_id)
            .values(messages_used=Subscription.messages_used + 1)
        )

    await db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(updated_at=datetime.now(timezone.utc))
    )
    await db.flush()

    return {
        "reply": reply,
        "session_id": session_id,
        "tokens_used": tokens_used,
    }


async def get_conversations(db: AsyncSession, bot_id: str, limit: int = 50, offset: int = 0) -> list:
    result = await db.execute(
        select(Conversation)
        .where(Conversation.bot_id == bot_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    conversations = result.scalars().all()

    output = []
    for conv in conversations:
        msg_count = await db.execute(
            select(func.count(Message.id)).where(Message.conversation_id == conv.id)
        )
        count = msg_count.scalar() or 0
        output.append({
            "id": conv.id,
            "session_id": conv.session_id,
            "channel": conv.channel,
            "visitor_name": conv.visitor_name,
            "visitor_email": conv.visitor_email,
            "created_at": conv.created_at,
            "message_count": count,
        })

    return output


async def get_conversation_detail(db: AsyncSession, conversation_id: str, owner_id: str | None = None) -> dict:
    query = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id)
    )
    if owner_id is not None:
        query = query.join(Bot, Conversation.bot_id == Bot.id).where(Bot.owner_id == owner_id)
    result = await db.execute(query)
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    return {
        "id": conv.id,
        "session_id": conv.session_id,
        "channel": conv.channel,
        "visitor_name": conv.visitor_name,
        "visitor_email": conv.visitor_email,
        "created_at": conv.created_at,
        "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at}
            for m in conv.messages
        ],
    }
