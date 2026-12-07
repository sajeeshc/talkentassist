import ipaddress
import socket
import time
import traceback
import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel

from app.database import get_db
from app.schemas.conversation import ChatRequest, ChatResponse, ConversationResponse, ConversationDetailResponse
from app.services.chat_service import process_chat, get_conversations, get_conversation_detail, detect_handoff_intent
from app.services.bot_service import get_bot
from app.middleware.auth import get_current_user
from app.middleware.rate_limit import rate_limit
from app.models.user import User
from app.services.ai_service import generate_response
from app.services.scraper_service import scrape_website

router = APIRouter(prefix="/api", tags=["Chat"])

# Rate limits & token-protection caps for public demo endpoints
demo_rate_limit = rate_limit(max_requests=20, window_seconds=3600)  # 20 demo chats/hour per IP
demo_scrape_rate_limit = rate_limit(max_requests=3, window_seconds=3600)  # 3 URL scrapes/hour per IP

# Ephemeral in-memory store for landing-page "Try With Your Website URL" demos
_DEMO_SITE_TTL_SECONDS = 1800  # 30 minutes
_DEMO_SITE_MAX_ENTRIES = 100
_DEMO_SITE_MAX_CHARS = 8000
_DEMO_SITE_MAX_MESSAGES = 10
_DEMO_DAILY_GLOBAL_CAP = 500
_DEMO_SITES: dict[str, dict] = {}
_DEMO_DAILY_USAGE = {"day": time.strftime("%Y-%m-%d", time.gmtime()), "count": 0}


def _check_and_increment_global_demo_cap() -> None:
    today = time.strftime("%Y-%m-%d", time.gmtime())
    if _DEMO_DAILY_USAGE["day"] != today:
        _DEMO_DAILY_USAGE["day"] = today
        _DEMO_DAILY_USAGE["count"] = 0
    if _DEMO_DAILY_USAGE["count"] >= _DEMO_DAILY_GLOBAL_CAP:
        raise HTTPException(
            status_code=429,
            detail="Daily demo capacity reached. Sign up free to create your own chatbot!",
        )
    _DEMO_DAILY_USAGE["count"] += 1


def _prune_demo_sites() -> None:
    now = time.time()
    expired = [k for k, v in _DEMO_SITES.items() if now - v["created_at"] > _DEMO_SITE_TTL_SECONDS]
    for k in expired:
        _DEMO_SITES.pop(k, None)
    while len(_DEMO_SITES) >= _DEMO_SITE_MAX_ENTRIES:
        oldest_key = min(_DEMO_SITES, key=lambda k: _DEMO_SITES[k]["created_at"])
        _DEMO_SITES.pop(oldest_key, None)


def _validate_public_url(raw_url: str) -> str:
    """Ensure URL is http(s) and does not resolve to local/private networks (SSRF protection)."""
    url = (raw_url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(status_code=400, detail="Enter a valid http:// or https:// URL")
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise HTTPException(status_code=400, detail="Local or private URLs are not allowed")
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise HTTPException(status_code=400, detail="Local or private URLs are not allowed")
    except socket.gaierror:
        raise HTTPException(status_code=400, detail="Could not resolve website domain")
    return url


# --- Demo chat endpoint (for landing page) ---
class DemoScrapeRequest(BaseModel):
    url: str


class DemoRequest(BaseModel):
    message: str
    site_id: str | None = None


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


@router.post("/chat/demo/scrape")
async def demo_scrape_site(
    data: DemoScrapeRequest,
    request: Request,
    _rate_limit: None = Depends(demo_scrape_rate_limit),
):
    """Scrape up to 3 public pages so visitors can test a live bot on their own website."""
    clean_url = _validate_public_url(data.url)
    try:
        pages = await scrape_website(clean_url, max_pages=3)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read website: {str(e)[:160]}")

    if not pages:
        raise HTTPException(status_code=400, detail="No readable text content found on that website")

    combined_parts = []
    for p in pages:
        combined_parts.append(f"Page: {p.get('title') or p.get('url')}\n{p.get('text', '')}")
    combined_text = "\n\n---\n\n".join(combined_parts)[:_DEMO_SITE_MAX_CHARS]
    site_title = (pages[0].get("title") or urlparse(clean_url).netloc).strip()[:120]

    _prune_demo_sites()
    site_id = str(uuid.uuid4())[:12]
    _DEMO_SITES[site_id] = {
        "url": clean_url,
        "title": site_title,
        "content": combined_text,
        "messages_used": 0,
        "created_at": time.time(),
    }
    return {
        "site_id": site_id,
        "title": site_title,
        "url": clean_url,
        "pages_scraped": len(pages),
    }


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

        system_prompt = DEMO_SYSTEM_PROMPT
        knowledge_context = None
        if data.site_id:
            _prune_demo_sites()
            site = _DEMO_SITES.get(data.site_id)
            if not site:
                return JSONResponse(status_code=404, content={"detail": "Demo site session expired. Please load your URL again."})
            if site.get("messages_used", 0) >= _DEMO_SITE_MAX_MESSAGES:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Demo limit reached for this website (10 messages). Sign up free to deploy your own bot!"},
                )
            site["messages_used"] = site.get("messages_used", 0) + 1
            knowledge_context = site["content"]
            system_prompt = (
                f"You are the AI support assistant for '{site['title']}' ({site['url']}). "
                "Answer visitor questions concisely and helpfully using the provided website content. "
                "If something isn't covered in the website content, say so honestly and suggest contacting their team."
            )

        _check_and_increment_global_demo_cap()

        response, _ = await generate_response(
            messages=[{"role": "user", "content": data.message}],
            system_prompt=system_prompt,
            model="gpt-4o-mini",
            temperature=0.7,
            max_tokens=300,
            knowledge_context=knowledge_context,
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
