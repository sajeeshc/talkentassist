"""Live Agent Handoff - WebSocket + REST API for real-time agent-visitor chat."""
import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db, async_session
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.bot import Bot
from app.models.conversation import Conversation, Message
from app.services.auth_service import decode_access_token
from app.services.email_service import notify_handoff_request

router = APIRouter(prefix="/api/livechat", tags=["Live Chat"])

# --- Connection Manager ---
class ConnectionManager:
    """Manages WebSocket connections for visitors and agents."""

    def __init__(self):
        # session_id -> WebSocket (visitor connections)
        self.visitor_connections: dict[str, WebSocket] = {}
        # user_id -> WebSocket (agent/business owner connections)
        self.agent_connections: dict[str, WebSocket] = {}

    async def connect_visitor(self, session_id: str, websocket: WebSocket):
        await websocket.accept()
        self.visitor_connections[session_id] = websocket

    async def connect_agent(self, user_id: str, websocket: WebSocket):
        await websocket.accept()
        self.agent_connections[user_id] = websocket

    def disconnect_visitor(self, session_id: str):
        self.visitor_connections.pop(session_id, None)

    def disconnect_agent(self, user_id: str):
        self.agent_connections.pop(user_id, None)

    async def send_to_visitor(self, session_id: str, message: dict):
        ws = self.visitor_connections.get(session_id)
        if ws:
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect_visitor(session_id)

    async def send_to_agent(self, user_id: str, message: dict):
        ws = self.agent_connections.get(user_id)
        if ws:
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect_agent(user_id)

    def is_visitor_online(self, session_id: str) -> bool:
        return session_id in self.visitor_connections

    def is_agent_online(self, user_id: str) -> bool:
        return user_id in self.agent_connections


manager = ConnectionManager()


# --- WebSocket for Visitors (widget) ---
@router.websocket("/ws/visitor/{session_id}")
async def visitor_websocket(websocket: WebSocket, session_id: str):
    """WebSocket for visitor chat widget to receive real-time agent messages."""
    await manager.connect_visitor(session_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            # Visitor sends a message via WebSocket (during agent mode)
            if data.get("type") == "message":
                async with async_session() as db:
                    result = await db.execute(
                        select(Conversation).where(Conversation.session_id == session_id)
                    )
                    conversation = result.scalar_one_or_none()
                    if conversation and conversation.status in ("waiting", "agent"):
                        # Save visitor message
                        msg = Message(
                            conversation_id=conversation.id,
                            role="user",
                            content=data["content"],
                            tokens_used=0,
                        )
                        db.add(msg)
                        await db.execute(
                            update(Conversation)
                            .where(Conversation.id == conversation.id)
                            .values(updated_at=datetime.now(timezone.utc))
                        )
                        await db.commit()

                        # Forward to agent
                        if conversation.agent_id:
                            await manager.send_to_agent(conversation.agent_id, {
                                "type": "visitor_message",
                                "session_id": session_id,
                                "conversation_id": conversation.id,
                                "content": data["content"],
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            })
                        else:
                            # Notify bot owner
                            bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
                            bot = bot_result.scalar_one_or_none()
                            if bot:
                                await manager.send_to_agent(bot.owner_id, {
                                    "type": "visitor_message",
                                    "session_id": session_id,
                                    "conversation_id": conversation.id,
                                    "content": data["content"],
                                    "timestamp": datetime.now(timezone.utc).isoformat(),
                                })
    except WebSocketDisconnect:
        manager.disconnect_visitor(session_id)


# --- WebSocket for Agents (dashboard) ---
@router.websocket("/ws/agent/{token}")
async def agent_websocket(websocket: WebSocket, token: str):
    """WebSocket for business owner dashboard to handle live conversations."""
    user_id = decode_access_token(token)
    if not user_id:
        await websocket.close(code=4001)
        return

    await manager.connect_agent(user_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()

            if data.get("type") == "agent_message":
                # Agent sends a message to visitor
                conversation_id = data.get("conversation_id")
                content = data.get("content", "").strip()
                if not conversation_id or not content:
                    continue

                async with async_session() as db:
                    result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conversation = result.scalar_one_or_none()
                    if not conversation:
                        continue

                    # Verify agent owns this bot
                    bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
                    bot = bot_result.scalar_one_or_none()
                    if not bot or bot.owner_id != user_id:
                        continue

                    # Update conversation status to agent if waiting
                    if conversation.status == "waiting":
                        await db.execute(
                            update(Conversation)
                            .where(Conversation.id == conversation_id)
                            .values(status="agent", agent_id=user_id)
                        )

                    # Save agent message
                    msg = Message(
                        conversation_id=conversation_id,
                        role="agent",
                        content=content,
                        tokens_used=0,
                    )
                    db.add(msg)
                    await db.execute(
                        update(Conversation)
                        .where(Conversation.id == conversation_id)
                        .values(updated_at=datetime.now(timezone.utc))
                    )
                    await db.commit()

                    # Send to visitor via WebSocket
                    await manager.send_to_visitor(conversation.session_id, {
                        "type": "agent_message",
                        "content": content,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })

            elif data.get("type") == "close_conversation":
                # Agent closes the conversation back to bot mode
                conversation_id = data.get("conversation_id")
                if not conversation_id:
                    continue

                async with async_session() as db:
                    await db.execute(
                        update(Conversation)
                        .where(Conversation.id == conversation_id)
                        .values(status="bot", agent_id=None)
                    )
                    await db.commit()

                    result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conversation = result.scalar_one_or_none()
                    if conversation:
                        await manager.send_to_visitor(conversation.session_id, {
                            "type": "status_change",
                            "status": "bot",
                            "message": "You're now chatting with our AI assistant again.",
                        })

    except WebSocketDisconnect:
        manager.disconnect_agent(user_id)


# --- REST Endpoints ---
@router.get("/pending")
async def get_pending_conversations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get conversations waiting for agent or currently being handled."""
    # Get bots owned by this user
    bots_result = await db.execute(select(Bot).where(Bot.owner_id == user.id))
    bot_ids = [b.id for b in bots_result.scalars().all()]

    if not bot_ids:
        return {"conversations": []}

    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(
            Conversation.bot_id.in_(bot_ids),
            Conversation.status.in_(["waiting", "agent"]),
        )
        .order_by(Conversation.updated_at.desc())
    )
    conversations = result.scalars().all()

    return {
        "conversations": [
            {
                "id": c.id,
                "bot_id": c.bot_id,
                "session_id": c.session_id,
                "status": c.status,
                "visitor_name": c.visitor_name or "Visitor",
                "channel": c.channel,
                "handoff_reason": c.handoff_reason,
                "last_message": c.messages[-1].content if c.messages else "",
                "last_message_role": c.messages[-1].role if c.messages else "",
                "message_count": len(c.messages),
                "updated_at": c.updated_at.isoformat(),
                "visitor_online": manager.is_visitor_online(c.session_id),
            }
            for c in conversations
        ]
    }


@router.get("/conversation/{conversation_id}")
async def get_livechat_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get full conversation messages for live chat."""
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Verify ownership
    bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
    bot = bot_result.scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    return {
        "id": conversation.id,
        "session_id": conversation.session_id,
        "status": conversation.status,
        "visitor_name": conversation.visitor_name or "Visitor",
        "channel": conversation.channel,
        "handoff_reason": conversation.handoff_reason,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat(),
            }
            for m in conversation.messages
        ],
    }


@router.post("/handoff/{conversation_id}")
async def trigger_handoff(
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Manually trigger handoff (called from widget or bot)."""
    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    await db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(status="waiting", handoff_reason="Visitor requested human agent")
    )

    # Notify the bot owner
    bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
    bot = bot_result.scalar_one_or_none()
    if bot:
        await manager.send_to_agent(bot.owner_id, {
            "type": "handoff_request",
            "conversation_id": conversation_id,
            "session_id": conversation.session_id,
            "visitor_name": conversation.visitor_name or "Visitor",
            "reason": "Visitor requested human agent",
        })
        # Email notification to bot owner
        from sqlalchemy import select as sa_select
        from app.models.user import User as UserModel
        owner_result = await db.execute(sa_select(UserModel).where(UserModel.id == bot.owner_id))
        owner = owner_result.scalar_one_or_none()
        if owner:
            notify_handoff_request(owner.email, {
                "visitor_name": conversation.visitor_name or "Visitor",
                "reason": "Visitor requested human agent",
                "conversation_id": conversation_id,
            })

    return {"status": "waiting", "message": "Agent has been notified"}


@router.post("/resolve/{conversation_id}")
async def resolve_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agent resolves conversation back to bot mode."""
    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    bot = (await db.execute(select(Bot).where(Bot.id == conversation.bot_id))).scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    await db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(status="bot", agent_id=None)
    )

    await manager.send_to_visitor(conversation.session_id, {
        "type": "status_change",
        "status": "bot",
        "message": "You're now chatting with our AI assistant again.",
    })

    return {"status": "bot", "message": "Conversation returned to bot"}


# --- REST fallback for visitor polling (no auth, uses session_id) ---
@router.get("/messages/{session_id}")
async def get_visitor_messages(
    session_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Visitor polls for new messages. Returns all agent messages for dedup on client."""
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.session_id == session_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        return {"messages": [], "status": "bot"}

    # Return all agent messages — client deduplicates by ID
    agent_messages = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": m.created_at.isoformat() if m.created_at else "",
        }
        for m in conversation.messages
        if m.role == "agent"
    ]

    return {"messages": agent_messages, "status": conversation.status}


# --- REST fallback for agent sending messages ---
@router.post("/send/{conversation_id}")
async def agent_send_message(
    conversation_id: str,
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agent sends message via REST (fallback when WebSocket unavailable)."""
    content = data.get("content", "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="Message content required")

    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Verify ownership
    bot_result = await db.execute(select(Bot).where(Bot.id == conversation.bot_id))
    bot = bot_result.scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Update status if waiting
    if conversation.status == "waiting":
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(status="agent", agent_id=user.id)
        )

    # Save message
    msg = Message(
        conversation_id=conversation_id,
        role="agent",
        content=content,
        tokens_used=0,
    )
    db.add(msg)
    await db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(updated_at=datetime.now(timezone.utc))
    )

    # Try WebSocket delivery
    try:
        await manager.send_to_visitor(conversation.session_id, {
            "type": "agent_message",
            "content": content,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        pass

    return {"status": "sent"}
