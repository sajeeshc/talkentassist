"""WhatsApp broadcast API — send an approved template to many recipients individually.

An approved Utility/Marketing template is sent to a supplied list of recipients (each
with optional personalization params). Sending runs in the BACKGROUND so large lists
don't block/time out the request; the dashboard polls campaign status. Usage is metered
against the subscription's separate broadcast_limit so campaigns never drain AI chat
credits. Replies from recipients are handled by the existing inbound webhook -> chatbot flow.
"""
import re
import asyncio
import logging
import csv
import io
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db, async_session
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.bot import Bot
from app.models.subscription import Subscription
from app.models.broadcast import Broadcast
from app.models.whatsapp_contact import WhatsAppContact
from app.services.whatsapp_service import send_whatsapp_template, get_opted_out_set, add_opt_out, remove_opt_out
from app.models.whatsapp_optout import WhatsAppOptOut

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/whatsapp", tags=["WhatsApp Broadcast"])

# WhatsApp expects E.164 digits without '+', e.g. 919895243772
_PHONE_RE = re.compile(r"^\d{8,15}$")
MAX_RECIPIENTS_PER_CALL = 5000
# Small pause between sends to pace delivery and protect the number's quality rating.
SEND_DELAY_SECONDS = 0.05
# How many per-recipient failures to persist for display.
MAX_STORED_FAILURES = 50


class BroadcastRecipient(BaseModel):
    phone: str
    params: list[str] = Field(default_factory=list)  # fills template body {{1}}, {{2}}, ...


class BroadcastRequest(BaseModel):
    template_name: str
    language: str = "en"
    recipients: list[BroadcastRecipient] = Field(default_factory=list)
    contact_ids: list[str] = Field(default_factory=list)
    scheduled_at: datetime | None = None


def _normalize_phone(raw: str) -> str | None:
    digits = re.sub(r"[^\d]", "", raw or "")
    return digits if _PHONE_RE.match(digits) else None


async def _run_broadcast(
    broadcast_id: str,
    user_id: str,
    phone_number_id: str,
    api_token: str,
    template_name: str,
    language: str,
    recipients: list[dict],
    reserved: int,
):
    """Background worker: send each template message, then reconcile the quota.

    Quota was reserved up-front (broadcast_used += reserved). Here we refund the
    difference for anything that failed, so the meter reflects only successful sends.
    """
    sent = 0
    failures: list[dict] = []
    async with async_session() as db:
        bc = (await db.execute(select(Broadcast).where(Broadcast.id == broadcast_id))).scalar_one_or_none()
        if bc:
            bc.status = "running"
            bc.updated_at = datetime.now(timezone.utc)
            await db.commit()

    for r in recipients:
        try:
            ok, info = await send_whatsapp_template(
                phone_number_id=phone_number_id,
                api_token=api_token,
                to=r["phone"],
                template_name=template_name,
                language=language,
                body_params=r.get("params") or None,
            )
        except Exception as e:  # never let one bad send kill the campaign
            ok, info = False, str(e)
        if ok:
            sent += 1
        elif len(failures) < MAX_STORED_FAILURES:
            failures.append({"phone": r["phone"], "error": str(info)[:200]})
        elif not ok:
            failures.append({"phone": r["phone"], "error": "…"})  # keep count accurate
            failures = failures[:MAX_STORED_FAILURES + 1]
        if SEND_DELAY_SECONDS:
            await asyncio.sleep(SEND_DELAY_SECONDS)

    failed = len(recipients) - sent
    refund = max(0, reserved - sent)
    async with async_session() as db:
        bc = (await db.execute(select(Broadcast).where(Broadcast.id == broadcast_id))).scalar_one_or_none()
        if bc:
            bc.status = "completed"
            bc.sent = sent
            bc.failed = failed
            bc.failures = failures[:MAX_STORED_FAILURES]
            bc.recipients_payload = None
            bc.updated_at = datetime.now(timezone.utc)
        if refund:
            sub = (await db.execute(select(Subscription).where(Subscription.user_id == user_id))).scalar_one_or_none()
            if sub:
                sub.broadcast_used = max(0, (sub.broadcast_used or 0) - refund)
        await db.commit()
    logger.info(f"[WA] Broadcast {broadcast_id} done: sent={sent} failed={failed} refund={refund}")


@router.post("/{bot_id}/broadcast")
async def send_broadcast(
    bot_id: str,
    data: BroadcastRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not data.template_name.strip():
        raise HTTPException(status_code=400, detail="template_name is required")
    if data.recipients and data.contact_ids:
        raise HTTPException(status_code=400, detail="Choose pasted recipients or saved contacts, not both")
    if not data.recipients and not data.contact_ids:
        raise HTTPException(status_code=400, detail="Select saved contacts or provide recipients")
    if len(data.recipients) > MAX_RECIPIENTS_PER_CALL or len(data.contact_ids) > MAX_RECIPIENTS_PER_CALL:
        raise HTTPException(status_code=400, detail=f"Max {MAX_RECIPIENTS_PER_CALL} recipients per request")

    # Bot ownership + WhatsApp connection
    bot = (await db.execute(select(Bot).where(Bot.id == bot_id))).scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Bot not found")
    if not bot.whatsapp_connected or not bot.whatsapp_phone_id or not bot.whatsapp_api_token:
        raise HTTPException(status_code=400, detail="WhatsApp is not connected for this bot")

    # Resolve saved recipients only when explicit per-contact opt-in is recorded.
    skipped_not_opted_in: list[str] = []
    skipped_opted_out: list[str] = []
    missing_contact_ids: list[str] = []
    source_recipients = list(data.recipients)
    if data.contact_ids:
        contacts_result = await db.execute(
            select(WhatsAppContact).where(
                WhatsAppContact.bot_id == bot_id,
                WhatsAppContact.id.in_(set(data.contact_ids)),
            )
        )
        contacts = contacts_result.scalars().all()
        by_id = {c.id: c for c in contacts}
        missing_contact_ids = [cid for cid in dict.fromkeys(data.contact_ids) if cid not in by_id]
        for cid in dict.fromkeys(data.contact_ids):
            contact = by_id.get(cid)
            if not contact:
                continue
            if not contact.opted_in or not contact.consent_source or not contact.consented_at:
                skipped_not_opted_in.append(contact.phone)
                continue
            source_recipients.append(BroadcastRecipient(phone=contact.phone, params=contact.template_params or []))

    # Validate & de-duplicate recipient phone numbers.
    seen: set[str] = set()
    valid: list[BroadcastRecipient] = []
    invalid: list[str] = []
    for r in source_recipients:
        norm = _normalize_phone(r.phone)
        if not norm:
            invalid.append(r.phone)
            continue
        if norm in seen:
            continue
        seen.add(norm)
        valid.append(BroadcastRecipient(phone=norm, params=r.params))

    if not valid:
        if skipped_not_opted_in:
            raise HTTPException(
                status_code=400,
                detail="No eligible contacts: all selected contacts lack complete opt-in consent records.",
            )
        raise HTTPException(status_code=400, detail="No valid recipient phone numbers")

    # Suppress opted-out numbers — the key protection against spam complaints/bans.
    opted_out = await get_opted_out_set(db, bot_id)
    skipped_opted_out = list(dict.fromkeys(
        skipped_opted_out + [r.phone for r in valid if r.phone in opted_out]
    ))
    valid = [r for r in valid if r.phone not in opted_out]
    if not valid:
        raise HTTPException(
            status_code=400,
            detail="No eligible recipients remain after consent and opt-out checks.",
        )

    # Quota check against the broadcast meter (reserve up-front so concurrent
    # campaigns can never collectively exceed the limit; failures are refunded later).
    sub = (await db.execute(select(Subscription).where(Subscription.user_id == user.id))).scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")
    remaining = (sub.broadcast_limit or 0) - (sub.broadcast_used or 0)
    if remaining <= 0:
        raise HTTPException(
            status_code=403,
            detail="Broadcast quota exhausted for this plan. Upgrade for more WhatsApp broadcasts.",
        )
    if len(valid) > remaining:
        raise HTTPException(
            status_code=403,
            detail=f"Not enough broadcast quota: need {len(valid)}, {remaining} left this cycle.",
        )

    reserved = len(valid)
    recipients_payload = [{"phone": r.phone, "params": r.params} for r in valid]

    # Validate optional schedule timestamp
    scheduled_at: datetime | None = None
    if data.scheduled_at is not None:
        scheduled_at = data.scheduled_at
        if scheduled_at.tzinfo is None:
            scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
        else:
            scheduled_at = scheduled_at.astimezone(timezone.utc)
        if scheduled_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="scheduled_at must be in the future")

    sub.broadcast_used = (sub.broadcast_used or 0) + reserved

    bc = Broadcast(
        bot_id=bot_id,
        user_id=user.id,
        template_name=data.template_name.strip(),
        language=data.language,
        status="scheduled" if scheduled_at else "queued",
        scheduled_at=scheduled_at,
        recipients_payload=recipients_payload if scheduled_at else None,
        total=reserved,
        skipped_opted_out=len(skipped_opted_out),
        skipped_not_opted_in=len(skipped_not_opted_in),
        invalid_count=len(invalid),
        failures=[],
    )
    db.add(bc)
    await db.flush()
    broadcast_id = bc.id
    # Commit the reservation + campaign row before the background task starts.
    await db.commit()

    if not scheduled_at:
        # Detached background send so the request returns immediately (no timeout on big lists).
        asyncio.create_task(_run_broadcast(
            broadcast_id=broadcast_id,
            user_id=user.id,
            phone_number_id=bot.whatsapp_phone_id,
            api_token=bot.whatsapp_api_token,
            template_name=data.template_name.strip(),
            language=data.language,
            recipients=recipients_payload,
            reserved=reserved,
        ))

    return {
        "status": "scheduled" if scheduled_at else "queued",
        "scheduled_at": scheduled_at.isoformat() if scheduled_at else None,
        "broadcast_id": broadcast_id,
        "template": data.template_name.strip(),
        "requested": len(data.recipients) if data.recipients else len(data.contact_ids),
        "valid_recipients": reserved,
        "invalid_numbers": invalid,
        "skipped_opted_out": skipped_opted_out,
        "skipped_not_opted_in": skipped_not_opted_in,
        "missing_contact_ids": missing_contact_ids,
        "broadcast_used": sub.broadcast_used,
        "broadcast_limit": sub.broadcast_limit,
    }


@router.get("/{bot_id}/broadcast/{broadcast_id}/status")
async def broadcast_status(
    bot_id: str,
    broadcast_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bc = (await db.execute(select(Broadcast).where(Broadcast.id == broadcast_id))).scalar_one_or_none()
    if not bc or bc.bot_id != bot_id or bc.user_id != user.id:
        raise HTTPException(status_code=404, detail="Broadcast not found")
    return {
        "id": bc.id,
        "status": bc.status,
        "template": bc.template_name,
        "scheduled_at": bc.scheduled_at.isoformat() if bc.scheduled_at else None,
        "total": bc.total,
        "sent": bc.sent,
        "failed": bc.failed,
        "skipped_opted_out": bc.skipped_opted_out,
        "skipped_not_opted_in": bc.skipped_not_opted_in,
        "invalid_count": bc.invalid_count,
        "failures": bc.failures or [],
        "created_at": bc.created_at.isoformat() if bc.created_at else None,
    }


@router.post("/{bot_id}/broadcast/{broadcast_id}/cancel")
async def cancel_scheduled_broadcast(
    bot_id: str,
    broadcast_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a scheduled broadcast before it runs and refund its reserved quota."""
    bc = (await db.execute(select(Broadcast).where(Broadcast.id == broadcast_id))).scalar_one_or_none()
    if not bc or bc.bot_id != bot_id or bc.user_id != user.id:
        raise HTTPException(status_code=404, detail="Broadcast not found")
    if bc.status != "scheduled":
        raise HTTPException(status_code=400, detail=f"Cannot cancel broadcast with status '{bc.status}'")

    bc.status = "cancelled"
    bc.recipients_payload = None
    bc.updated_at = datetime.now(timezone.utc)

    sub = (await db.execute(select(Subscription).where(Subscription.user_id == user.id))).scalar_one_or_none()
    if sub and bc.total:
        sub.broadcast_used = max(0, (sub.broadcast_used or 0) - bc.total)

    await db.commit()
    return {
        "status": "cancelled",
        "broadcast_id": bc.id,
        "broadcast_used": sub.broadcast_used if sub else 0,
        "broadcast_limit": sub.broadcast_limit if sub else 0,
    }


async def dispatch_due_broadcasts() -> int:
    """Find scheduled broadcasts whose scheduled_at <= now and start them."""
    now = datetime.now(timezone.utc)
    to_launch: list[dict] = []

    async with async_session() as db:
        rows = await db.execute(
            select(Broadcast)
            .where(Broadcast.status == "scheduled", Broadcast.scheduled_at <= now)
            .order_by(Broadcast.scheduled_at.asc())
            .limit(20)
        )
        due = rows.scalars().all()
        for bc in due:
            bot = (await db.execute(select(Bot).where(Bot.id == bc.bot_id))).scalar_one_or_none()
            if not bot or not bot.whatsapp_connected or not bot.whatsapp_phone_id or not bot.whatsapp_api_token:
                bc.status = "failed"
                bc.failures = [{"phone": "-", "error": "WhatsApp disconnected before scheduled send"}]
                bc.recipients_payload = None
                bc.updated_at = now
                sub = (await db.execute(select(Subscription).where(Subscription.user_id == bc.user_id))).scalar_one_or_none()
                if sub and bc.total:
                    sub.broadcast_used = max(0, (sub.broadcast_used or 0) - bc.total)
                continue

            recipients = bc.recipients_payload or []
            bc.status = "running"
            bc.updated_at = now
            to_launch.append({
                "broadcast_id": bc.id,
                "user_id": bc.user_id,
                "phone_number_id": bot.whatsapp_phone_id,
                "api_token": bot.whatsapp_api_token,
                "template_name": bc.template_name,
                "language": bc.language,
                "recipients": recipients,
                "reserved": bc.total,
            })
        if due:
            await db.commit()

    for job in to_launch:
        asyncio.create_task(_run_broadcast(**job))
    return len(to_launch)


@router.get("/{bot_id}/broadcasts")
async def list_broadcasts(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    rows = await db.execute(
        select(Broadcast).where(Broadcast.bot_id == bot_id, Broadcast.user_id == user.id)
        .order_by(Broadcast.created_at.desc()).limit(20)
    )
    items = rows.scalars().all()
    return {
        "broadcasts": [
            {
                "id": b.id, "status": b.status, "template": b.template_name,
                "scheduled_at": b.scheduled_at.isoformat() if b.scheduled_at else None,
                "total": b.total, "sent": b.sent, "failed": b.failed,
                "skipped_opted_out": b.skipped_opted_out,
                "skipped_not_opted_in": b.skipped_not_opted_in,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in items
        ]
    }


@router.get("/{bot_id}/broadcast/quota")
async def broadcast_quota(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = (await db.execute(select(Bot).where(Bot.id == bot_id))).scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Bot not found")
    sub = (await db.execute(select(Subscription).where(Subscription.user_id == user.id))).scalar_one_or_none()
    used = (sub.broadcast_used or 0) if sub else 0
    limit = (sub.broadcast_limit or 0) if sub else 0
    return {
        "broadcast_used": used,
        "broadcast_limit": limit,
        "remaining": max(0, limit - used),
        "whatsapp_connected": bool(bot.whatsapp_connected),
    }


async def _owned_bot(db: AsyncSession, bot_id: str, user: User) -> Bot:
    bot = (await db.execute(select(Bot).where(Bot.id == bot_id))).scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Bot not found")
    return bot


class OptOutRequest(BaseModel):
    phone: str


class ContactCreateRequest(BaseModel):
    phone: str
    name: str | None = None
    opted_in: bool = False
    consent_source: str | None = None
    template_params: list[str] = Field(default_factory=list)


@router.get("/{bot_id}/contacts")
async def list_contacts(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    rows = await db.execute(
        select(WhatsAppContact)
        .where(WhatsAppContact.bot_id == bot_id)
        .order_by(WhatsAppContact.created_at.desc())
        .limit(5000)
    )
    items = rows.scalars().all()
    opted_out = await get_opted_out_set(db, bot_id)
    return {
        "total": len(items),
        "contacts": [
            {
                "id": c.id,
                "phone": c.phone,
                "name": c.name,
                "opted_in": bool(c.opted_in) and c.phone not in opted_out,
                "consent_source": c.consent_source,
                "consented_at": c.consented_at.isoformat() if c.consented_at else None,
                "template_params": c.template_params or [],
            }
            for c in items
        ],
    }


@router.post("/{bot_id}/contacts")
async def create_contact(
    bot_id: str,
    data: ContactCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    phone = _normalize_phone(data.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Invalid phone number; include country code")
    if data.opted_in and not (data.consent_source or "").strip():
        raise HTTPException(status_code=400, detail="consent_source is required when opted_in is true")
    existing = (await db.execute(select(WhatsAppContact).where(
        WhatsAppContact.bot_id == bot_id, WhatsAppContact.phone == phone
    ))).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if existing:
        existing.name = data.name
        existing.opted_in = data.opted_in
        existing.consent_source = data.consent_source.strip() if data.opted_in and data.consent_source else None
        existing.consented_at = now if data.opted_in else None
        existing.template_params = data.template_params
        contact = existing
    else:
        contact = WhatsAppContact(
            bot_id=bot_id,
            phone=phone,
            name=data.name,
            opted_in=data.opted_in,
            consent_source=data.consent_source.strip() if data.opted_in and data.consent_source else None,
            consented_at=now if data.opted_in else None,
            template_params=data.template_params,
        )
        db.add(contact)
    await db.flush()
    return {"status": "saved", "id": contact.id, "phone": contact.phone, "opted_in": contact.opted_in}


@router.post("/{bot_id}/contacts/import")
async def import_contacts_csv(
    bot_id: str,
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import CSV text; opted-in rows need a source, with record time defaulting to import time."""
    await _owned_bot(db, bot_id, user)
    csv_text = data.get("csv_text")
    consent_source = (data.get("consent_source") or "").strip()
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise HTTPException(status_code=400, detail="CSV content is required")
    if len(csv_text.encode("utf-8")) > 2_000_000:
        raise HTTPException(status_code=413, detail="CSV must be 2 MB or smaller")
    try:
        reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
        headers = {str(h or "").strip().lower() for h in (reader.fieldnames or [])}
        if "phone" not in headers or "opted_in" not in headers:
            raise HTTPException(status_code=400, detail="CSV must include phone and opted_in columns")
        rows = list(reader)
    except csv.Error as e:
        raise HTTPException(status_code=400, detail=f"Invalid CSV: {e}")
    if len(rows) > 5000:
        raise HTTPException(status_code=400, detail="Maximum 5,000 contacts per import")

    existing_rows = await db.execute(select(WhatsAppContact).where(WhatsAppContact.bot_id == bot_id))
    existing_by_phone = {c.phone: c for c in existing_rows.scalars().all()}
    now = datetime.now(timezone.utc)
    seen: set[str] = set()
    added = updated = invalid = duplicates = consent_missing = 0
    accepted_values = {"1", "true", "yes", "y", "opted_in", "opted-in"}

    for row in rows:
        normalized_row = {str(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        phone = _normalize_phone(normalized_row.get("phone", ""))
        if not phone:
            invalid += 1
            continue
        if phone in seen:
            duplicates += 1
            continue
        seen.add(phone)
        opted_in = normalized_row.get("opted_in", "").lower() in accepted_values
        source = normalized_row.get("consent_source") or consent_source
        consented_at = None
        if opted_in and normalized_row.get("consented_at"):
            try:
                consented_at = datetime.fromisoformat(normalized_row["consented_at"].replace("Z", "+00:00"))
                if consented_at.tzinfo is None:
                    consented_at = consented_at.replace(tzinfo=timezone.utc)
            except ValueError:
                consented_at = None
                consent_missing += 1
                opted_in = False
        elif opted_in and source:
            consented_at = now
        if opted_in and not source:
            opted_in = False
            consent_missing += 1
        params = [
            value for key, value in normalized_row.items()
            if key not in {"phone", "name", "opted_in", "consent_source", "consented_at"}
        ]
        contact = existing_by_phone.get(phone)
        if contact:
            contact.name = normalized_row.get("name") or contact.name
            contact.opted_in = opted_in
            contact.consent_source = source if opted_in else None
            contact.consented_at = consented_at if opted_in else None
            contact.template_params = params
            updated += 1
        else:
            contact = WhatsAppContact(
                bot_id=bot_id,
                phone=phone,
                name=normalized_row.get("name") or None,
                opted_in=opted_in,
                consent_source=source if opted_in else None,
                consented_at=consented_at if opted_in else None,
                template_params=params,
            )
            db.add(contact)
            existing_by_phone[phone] = contact
            added += 1

    await db.flush()
    return {
        "status": "imported",
        "added": added,
        "updated": updated,
        "invalid": invalid,
        "duplicates": duplicates,
        "consent_missing": consent_missing,
        "total_contacts": len(existing_by_phone),
    }


@router.delete("/{bot_id}/contacts/{contact_id}")
async def delete_contact(
    bot_id: str,
    contact_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    contact = (await db.execute(select(WhatsAppContact).where(
        WhatsAppContact.id == contact_id, WhatsAppContact.bot_id == bot_id
    ))).scalar_one_or_none()
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    await db.delete(contact)
    return {"status": "deleted"}


@router.get("/{bot_id}/opt-outs")
async def list_opt_outs(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    rows = await db.execute(
        select(WhatsAppOptOut).where(WhatsAppOptOut.bot_id == bot_id).order_by(WhatsAppOptOut.created_at.desc())
    )
    items = rows.scalars().all()
    return {
        "total": len(items),
        "opt_outs": [
            {"phone": o.phone, "reason": o.reason, "created_at": o.created_at.isoformat() if o.created_at else None}
            for o in items
        ],
    }


@router.post("/{bot_id}/opt-outs")
async def add_opt_out_manual(
    bot_id: str,
    data: OptOutRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    norm = _normalize_phone(data.phone)
    if not norm:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    await add_opt_out(db, bot_id, norm, reason="manual")
    return {"status": "ok", "phone": norm}


@router.delete("/{bot_id}/opt-outs/{phone}")
async def remove_opt_out_manual(
    bot_id: str,
    phone: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(db, bot_id, user)
    norm = _normalize_phone(phone)
    if not norm:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    await remove_opt_out(db, bot_id, norm)
    return {"status": "ok", "phone": norm}
