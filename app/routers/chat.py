from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
import traceback

from app.database import get_db
from app.schemas.conversation import ChatRequest, ChatResponse, ConversationResponse, ConversationDetailResponse
from app.services.chat_service import process_chat, get_conversations, get_conversation_detail, detect_handoff_intent
from app.services.bot_service import get_bot
from app.middleware.auth import get_current_user
from app.middleware.rate_limit import rate_limit
from app.models.user import User
from app.services.ai_service import generate_response

router = APIRouter(prefix="/api", tags=["Chat"])

# Rate limit for demo chat: 10 requests per minute per IP
demo_rate_limit = rate_limit(max_requests=10, window_seconds=60)


# --- Demo chat endpoint (for landing page) ---
class DemoRequest(BaseModel):
    message: str


DEMO_SYSTEM_PROMPT = """You are a helpful assistant for Talkent Assist, an AI chatbot platform. Answer questions about the platform concisely.

Key information:
- Talkent Assist lets businesses create AI chatbots for their website and WhatsApp
- Features: Custom AI personality, knowledge base training, web widget, WhatsApp integration, conversation dashboard, REST API
- Pricing: Free (₹0, 1 bot, 500 msgs), Starter (₹999/mo, 2 bots, 5k msgs), Pro (₹2,999/mo, 5 bots, 15k msgs), Business (₹7,999/mo, 15 bots, 50k msgs), Enterprise (₹14,999/mo, 50 bots, 100k msgs)
- Setup takes 60 seconds, no coding required
- Embed with 3 lines of code
- AI understands context and gives human-like responses
- Upload FAQs, docs, product info to train your bot

Keep responses brief and helpful. If asked about something unrelated to Talkent Assist, politely redirect to the platform features."""


@router.post("/chat/demo")
async def demo_chat(
    data: DemoRequest,
    request: Request,
    _rate_limit: None = Depends(demo_rate_limit),
):
    """Demo endpoint for landing page. No auth, no bot required."""
    try:
        # Check for handoff intent in demo
        if detect_handoff_intent(data.message):
            return {"response": "In a live deployment, I would connect you to a human agent right now! 🎧 This is a demo — to enable Live Agent Handoff, create your bot and embed the widget on your site."}

        response, _ = await generate_response(
            messages=[{"role": "user", "content": data.message}],
            system_prompt=DEMO_SYSTEM_PROMPT,
            model="gpt-4o-mini",
            temperature=0.7,
            max_tokens=300,
        )
        return {"response": response}
    except Exception as e:
        print(f"DEMO CHAT ERROR: {e}")
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"detail": "Demo temporarily unavailable. Please try again later."})


# --- Public chat endpoint (for widget / end-users) ---
@router.post("/chat/{bot_id}", response_model=ChatResponse)
async def chat(
    bot_id: str,
    data: ChatRequest,
    db: AsyncSession = Depends(get_db),
):
    """Public endpoint: visitors chat with a bot. No auth required."""
    try:
        result = await process_chat(
            db=db,
            bot_id=bot_id,
            message=data.message,
            session_id=data.session_id,
            channel="web",
            visitor_name=data.visitor_name,
            visitor_email=data.visitor_email,
            language=data.language,
        )
        return ChatResponse(**result)
    except Exception as e:
        tb = traceback.format_exc()
        print(f"CHAT ERROR: {e}\n{tb}")
        return JSONResponse(status_code=500, content={"detail": str(e)})


# --- Owner endpoints (view conversations) ---
@router.get("/bots/{bot_id}/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    bot_id: str,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Verify ownership
    await get_bot(db, bot_id, user.id)
    conversations = await get_conversations(db, bot_id, limit, offset)
    return conversations


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
async def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_conversation_detail(db, conversation_id)
