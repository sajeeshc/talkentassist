import hashlib
import hmac
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.user import User
from app.routers.admin import require_admin
from app.services.whatsapp_service import handle_whatsapp_message, verify_whatsapp_token

router = APIRouter(prefix="/api/webhooks", tags=["Webhooks"])


@router.get("/whatsapp")
async def verify_whatsapp(request: Request, db: AsyncSession = Depends(get_db)):
    """WhatsApp webhook verification (GET request from Meta).
    Checks the verify_token against all connected bots, or falls back to
    WHATSAPP_VERIFY_TOKEN env var for initial setup.
    """
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge")

    if mode == "subscribe" and token and challenge:
        # Check against bot-level tokens
        is_valid = await verify_whatsapp_token(db, token)
        # Fallback: check global env var (for initial webhook setup)
        if not is_valid:
            global_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
            is_valid = (global_token and token == global_token)
        if is_valid:
            return PlainTextResponse(content=challenge)

    return PlainTextResponse(content="Verification failed", status_code=403)


@router.post("/whatsapp")
async def whatsapp_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Receive incoming WhatsApp messages.
    Routes to the correct bot based on phone_number_id.
    """
    raw_body = await request.body()
    app_secret = get_settings().whatsapp_app_secret
    if app_secret:
        sig_header = request.headers.get("x-hub-signature-256", "")
        expected = "sha256=" + hmac.new(
            app_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        if not sig_header or not hmac.compare_digest(expected, sig_header):
            raise HTTPException(status_code=403, detail="Invalid Meta webhook signature")

    body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    await handle_whatsapp_message(db, body)
    return {"status": "ok"}


@router.get("/whatsapp/debug")
async def whatsapp_debug(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Debug endpoint to check WhatsApp-connected bots."""
    from sqlalchemy import select
    from app.models.bot import Bot
    result = await db.execute(
        select(Bot).where(Bot.whatsapp_connected == True)
    )
    bots = result.scalars().all()
    return {
        "connected_bots": [
            {
                "id": str(bot.id),
                "name": bot.name,
                "phone_id": bot.whatsapp_phone_id,
                "has_token": bool(bot.whatsapp_api_token),
                "verify_token": bot.whatsapp_verify_token,
            }
            for bot in bots
        ],
        "global_verify_token": os.environ.get("WHATSAPP_VERIFY_TOKEN", "NOT SET"),
    }


@router.get("/whatsapp/test-send")
async def whatsapp_test_send(
    to: str,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Test sending a WhatsApp message. Usage: ?to=919876543210"""
    from sqlalchemy import select
    from app.models.bot import Bot
    from app.services.whatsapp_service import send_whatsapp_message
    import httpx

    result = await db.execute(
        select(Bot).where(Bot.whatsapp_connected == True)
    )
    bot = result.scalars().first()
    if not bot:
        return {"error": "No connected bot found"}

    url = f"https://graph.facebook.com/v21.0/{bot.whatsapp_phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {bot.whatsapp_api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": "Hello! This is a test from your chatbot."},
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, headers=headers)
    return {"status_code": resp.status_code, "response": resp.json()}
