import httpx
import logging
from datetime import datetime, timezone
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bot import Bot
from app.models.whatsapp_contact import WhatsAppContact
from app.models.whatsapp_optout import WhatsAppOptOut
from app.services.chat_service import process_chat

logger = logging.getLogger(__name__)

# Exact-match keywords (whole message) so normal chat isn't misread as an opt-out.
OPT_OUT_KEYWORDS = {"stop", "unsubscribe", "cancel", "quit", "opt out", "optout", "end"}
OPT_IN_KEYWORDS = {"start", "unstop", "subscribe", "resume", "opt in", "optin"}


async def is_opted_out(db: AsyncSession, bot_id: str, phone: str) -> bool:
    row = await db.execute(
        select(WhatsAppOptOut.id).where(
            WhatsAppOptOut.bot_id == bot_id, WhatsAppOptOut.phone == phone
        )
    )
    return row.scalar_one_or_none() is not None


async def get_opted_out_set(db: AsyncSession, bot_id: str) -> set[str]:
    rows = await db.execute(
        select(WhatsAppOptOut.phone).where(WhatsAppOptOut.bot_id == bot_id)
    )
    return {r[0] for r in rows.all()}


async def add_opt_out(db: AsyncSession, bot_id: str, phone: str, reason: str = "user_stop") -> None:
    if not await is_opted_out(db, bot_id, phone):
        db.add(WhatsAppOptOut(bot_id=bot_id, phone=phone, reason=reason))
    contact = (await db.execute(select(WhatsAppContact).where(
        WhatsAppContact.bot_id == bot_id, WhatsAppContact.phone == phone
    ))).scalar_one_or_none()
    if contact:
        contact.opted_in = False
    await db.flush()


async def remove_opt_out(db: AsyncSession, bot_id: str, phone: str) -> None:
    await db.execute(
        delete(WhatsAppOptOut).where(
            WhatsAppOptOut.bot_id == bot_id, WhatsAppOptOut.phone == phone
        )
    )
    await db.flush()


async def handle_whatsapp_message(db: AsyncSession, body: dict) -> None:
    """Process incoming WhatsApp message via Meta Cloud API.
    Routes to the correct bot based on the phone_number_id (per-customer).
    """
    try:
        logger.info(f"[WA] Received webhook body: {body}")
        entry = body.get("entry", [])
        if not entry:
            logger.warning("[WA] No entry in body")
            return

        changes = entry[0].get("changes", [])
        if not changes:
            logger.warning("[WA] No changes in entry")
            return

        value = changes[0].get("value", {})
        messages = value.get("messages", [])
        if not messages:
            logger.info("[WA] No messages (status update or other event)")
            return

        message = messages[0]
        sender = message.get("from", "")
        text = message.get("text", {}).get("body", "")
        phone_number_id = value.get("metadata", {}).get("phone_number_id", "")

        logger.info(f"[WA] Message from {sender}: '{text}' | phone_number_id: {phone_number_id}")

        if not text or not sender:
            logger.warning("[WA] Missing text or sender")
            return

        # Find bot linked to this WhatsApp phone number
        result = await db.execute(
            select(Bot).where(
                Bot.whatsapp_phone_id == phone_number_id,
                Bot.whatsapp_connected == True,
            )
        )
        bot = result.scalar_one_or_none()
        if not bot or not bot.whatsapp_api_token:
            logger.warning(f"[WA] No bot found for phone_number_id={phone_number_id}")
            return

        logger.info(f"[WA] Matched bot: {bot.name} (id={bot.id})")

        # Opt-out / opt-in handling BEFORE the chatbot, so a STOP is never treated as chat.
        normalized = "".join(ch for ch in sender if ch.isdigit())
        text_key = text.strip().lower()
        if text_key in OPT_OUT_KEYWORDS:
            await add_opt_out(db, bot.id, normalized, reason="user_stop")
            logger.info(f"[WA] Opt-out recorded for {normalized} (bot {bot.id})")
            await send_whatsapp_message(
                phone_number_id, bot.whatsapp_api_token, sender,
                "You've been unsubscribed and won't receive further broadcast messages. Reply START to opt back in.",
            )
            return
        if text_key in OPT_IN_KEYWORDS:
            await remove_opt_out(db, bot.id, normalized)
            contact = (await db.execute(select(WhatsAppContact).where(
                WhatsAppContact.bot_id == bot.id, WhatsAppContact.phone == normalized
            ))).scalar_one_or_none()
            now = datetime.now(timezone.utc)
            if contact:
                contact.opted_in = True
                contact.consent_source = "WhatsApp START"
                contact.consented_at = now
            else:
                db.add(WhatsAppContact(
                    bot_id=bot.id,
                    phone=normalized,
                    name=sender,
                    opted_in=True,
                    consent_source="WhatsApp START",
                    consented_at=now,
                    template_params=[],
                ))
            await db.flush()
            logger.info(f"[WA] Opt-in (re-subscribe) for {normalized} (bot {bot.id})")
            await send_whatsapp_message(
                phone_number_id, bot.whatsapp_api_token, sender,
                "You're re-subscribed and will receive updates again. Reply STOP anytime to unsubscribe.",
            )
            return

        # Process through chat engine
        response = await process_chat(
            db=db,
            bot_id=bot.id,
            message=text,
            session_id=f"wa_{sender}",
            channel="whatsapp",
            visitor_name=sender,
        )

        logger.info(f"[WA] Bot reply: {response['reply'][:100]}")

        # Send reply via WhatsApp using the customer's own token
        await send_whatsapp_message(
            phone_number_id=phone_number_id,
            api_token=bot.whatsapp_api_token,
            to=sender,
            text=response["reply"],
        )

    except Exception as e:
        logger.error(f"[WA] Error handling message: {e}", exc_info=True)


async def send_whatsapp_message(
    phone_number_id: str, api_token: str, to: str, text: str
) -> None:
    """Send a message via WhatsApp Cloud API using the customer's token."""
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            logger.error(f"[WA] Send failed ({resp.status_code}): {resp.text}")
        else:
            logger.info(f"[WA] Message sent successfully to {to}")


async def send_whatsapp_template(
    phone_number_id: str,
    api_token: str,
    to: str,
    template_name: str,
    language: str = "en",
    body_params: list[str] | None = None,
) -> tuple[bool, str | None]:
    """Send an approved WhatsApp template message (required to initiate a chat
    outside the 24-hour customer service window). Returns (ok, message_id_or_error)."""
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    template: dict = {"name": template_name, "language": {"code": language}}
    if body_params:
        template["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)} for p in body_params],
        }]
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": template,
    }

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            msg_id = (data.get("messages") or [{}])[0].get("id")
            return True, msg_id
        logger.error(f"[WA] Template send failed to {to} ({resp.status_code}): {resp.text}")
        return False, f"{resp.status_code}: {resp.text[:200]}"
    except Exception as e:
        logger.error(f"[WA] Template send error to {to}: {e}")
        return False, str(e)


async def verify_whatsapp_token(db: AsyncSession, verify_token: str) -> bool:
    """Check if any bot uses this verify token (for webhook verification)."""
    result = await db.execute(
        select(Bot).where(
            Bot.whatsapp_verify_token == verify_token,
            Bot.whatsapp_connected == True,
        )
    )
    return result.scalar_one_or_none() is not None
