"""Leads API — capture, list, update, export leads."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from datetime import datetime, timezone
import csv
import io

from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.bot import Bot
from app.models.lead import Lead
from app.services.webhook_service import fire_webhook_background
from app.services.email_service import notify_new_lead

router = APIRouter(prefix="/api/leads", tags=["Leads"])


# --- Schemas ---
class LeadCapture(BaseModel):
    bot_id: str
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    message: str | None = None
    session_id: str | None = None
    source: str = "widget"
    extra_data: dict | None = None


class LeadUpdate(BaseModel):
    status: str | None = None
    tags: list[str] | None = None
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None


# --- Public endpoint (widget submits leads) ---
@router.post("/capture")
async def capture_lead(
    data: LeadCapture,
    db: AsyncSession = Depends(get_db),
):
    """Public endpoint: widget submits a lead. No auth required."""
    # Verify bot exists
    result = await db.execute(select(Bot).where(Bot.id == data.bot_id))
    bot = result.scalar_one_or_none()
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    if not bot.lead_capture_enabled:
        return {"status": "disabled", "message": "Lead capture is not enabled for this bot"}

    # Check for duplicate (same email + bot within last hour)
    if data.email:
        existing = await db.execute(
            select(Lead).where(
                Lead.bot_id == data.bot_id,
                Lead.email == data.email,
            ).order_by(Lead.created_at.desc()).limit(1)
        )
        existing_lead = existing.scalar_one_or_none()
        if existing_lead:
            # Update existing lead instead of creating duplicate
            if data.name and not existing_lead.name:
                existing_lead.name = data.name
            if data.phone and not existing_lead.phone:
                existing_lead.phone = data.phone
            if data.company and not existing_lead.company:
                existing_lead.company = data.company
            existing_lead.updated_at = datetime.now(timezone.utc)
            return {"status": "updated", "lead_id": existing_lead.id}

    # Find conversation_id from session
    conversation_id = None
    if data.session_id:
        from app.models.conversation import Conversation
        conv_result = await db.execute(
            select(Conversation).where(
                Conversation.bot_id == data.bot_id,
                Conversation.session_id == data.session_id,
            )
        )
        conv = conv_result.scalar_one_or_none()
        if conv:
            conversation_id = conv.id
            # Also update visitor name/email on the conversation
            if data.name:
                conv.visitor_name = data.name
            if data.email:
                conv.visitor_email = data.email

    # Create lead
    lead = Lead(
        bot_id=data.bot_id,
        conversation_id=conversation_id,
        name=data.name,
        email=data.email,
        phone=data.phone,
        company=data.company,
        message=data.message,
        source=data.source,
        extra_data=data.extra_data,
    )
    db.add(lead)
    await db.flush()

    # Fire webhook
    if bot.webhook_url:
        webhook_events = bot.webhook_events or {}
        if webhook_events.get("new_lead", True):
            fire_webhook_background(bot.webhook_url, "new_lead", {
                "lead_id": lead.id,
                "bot_id": bot.id,
                "bot_name": bot.name,
                "name": data.name,
                "email": data.email,
                "phone": data.phone,
                "company": data.company,
                "message": data.message,
                "source": data.source,
            })

    # Email notification to bot owner
    owner_result = await db.execute(select(User).where(User.id == bot.owner_id))
    owner = owner_result.scalar_one_or_none()
    if owner:
        notify_new_lead(owner.email, {
            "bot_name": bot.name,
            "name": data.name,
            "email": data.email,
            "phone": data.phone,
            "company": data.company,
            "message": data.message,
        })

    return {"status": "captured", "lead_id": lead.id}


# --- Owner endpoints ---
@router.get("")
async def list_leads(
    bot_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List leads for the authenticated user's bots."""
    # Get user's bot IDs
    bots_result = await db.execute(select(Bot).where(Bot.owner_id == user.id))
    user_bots = bots_result.scalars().all()
    bot_ids = [b.id for b in user_bots]

    if not bot_ids:
        return {"leads": [], "total": 0}

    query = select(Lead).where(Lead.bot_id.in_(bot_ids))

    if bot_id and bot_id in bot_ids:
        query = select(Lead).where(Lead.bot_id == bot_id)

    if status:
        query = query.where(Lead.status == status)

    # Count total
    count_query = select(func.count(Lead.id)).where(Lead.bot_id.in_(bot_ids))
    if bot_id and bot_id in bot_ids:
        count_query = select(func.count(Lead.id)).where(Lead.bot_id == bot_id)
    if status:
        count_query = count_query.where(Lead.status == status)
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Fetch leads
    result = await db.execute(
        query.order_by(Lead.created_at.desc()).limit(limit).offset(offset)
    )
    leads = result.scalars().all()

    # Map bot names
    bot_name_map = {b.id: b.name for b in user_bots}

    return {
        "leads": [
            {
                "id": l.id,
                "bot_id": l.bot_id,
                "bot_name": bot_name_map.get(l.bot_id, ""),
                "name": l.name,
                "email": l.email,
                "phone": l.phone,
                "company": l.company,
                "message": l.message,
                "source": l.source,
                "status": l.status,
                "tags": l.tags,
                "created_at": l.created_at.isoformat(),
            }
            for l in leads
        ],
        "total": total,
    }


@router.get("/export")
async def export_leads_csv(
    bot_id: str | None = None,
    token: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Export leads as CSV. Accepts token as query param for browser download.
    Requires Starter plan or above.
    """
    from app.services.auth_service import decode_access_token, get_user_by_id

    if not token:
        raise HTTPException(status_code=401, detail="Token required")
    user_id = decode_access_token(token)
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = await get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    
    # Restrict CSV export to paid plans
    if not user.subscription or user.subscription.plan == "free":
        raise HTTPException(
            status_code=403,
            detail="CSV export requires Starter plan or above. Upgrade to export your leads."
        )
    
    bots_result = await db.execute(select(Bot).where(Bot.owner_id == user.id))
    bot_ids = [b.id for b in bots_result.scalars().all()]

    if not bot_ids:
        raise HTTPException(status_code=404, detail="No bots found")

    query = select(Lead).where(Lead.bot_id.in_(bot_ids))
    if bot_id and bot_id in bot_ids:
        query = select(Lead).where(Lead.bot_id == bot_id)

    result = await db.execute(query.order_by(Lead.created_at.desc()))
    leads = result.scalars().all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Name", "Email", "Phone", "Company", "Message", "Source", "Status", "Date"])
    for l in leads:
        writer.writerow([
            l.name or "",
            l.email or "",
            l.phone or "",
            l.company or "",
            l.message or "",
            l.source,
            l.status,
            l.created_at.strftime("%Y-%m-%d %H:%M") if l.created_at else "",
        ])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=leads.csv"},
    )


@router.patch("/{lead_id}")
async def update_lead(
    lead_id: str,
    data: LeadUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update lead status or info."""
    result = await db.execute(select(Lead).where(Lead.id == lead_id))
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    # Verify ownership
    bot_result = await db.execute(select(Bot).where(Bot.id == lead.bot_id))
    bot = bot_result.scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    if data.status:
        lead.status = data.status
    if data.tags is not None:
        lead.tags = data.tags
    if data.name:
        lead.name = data.name
    if data.email:
        lead.email = data.email
    if data.phone:
        lead.phone = data.phone
    if data.company:
        lead.company = data.company
    lead.updated_at = datetime.now(timezone.utc)

    return {"status": "updated"}


@router.delete("/{lead_id}")
async def delete_lead(
    lead_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a lead."""
    result = await db.execute(select(Lead).where(Lead.id == lead_id))
    lead = result.scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    bot_result = await db.execute(select(Bot).where(Bot.id == lead.bot_id))
    bot = bot_result.scalar_one_or_none()
    if not bot or bot.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    await db.delete(lead)
    return {"status": "deleted"}
