"""Onboarding & Referral API — wizard flow and referral tracking."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel

from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.bot import Bot
from app.models.subscription import Subscription
from app.services.scraper_service import scrape_website
from app.services.rag_service import index_document
from app.config import get_settings

settings = get_settings()
router = APIRouter(prefix="/api", tags=["Onboarding & Referrals"])


# --- Onboarding ---
class OnboardingRequest(BaseModel):
    website_url: str | None = None
    bot_name: str | None = None
    industry: str | None = None  # e-commerce, saas, restaurant, real-estate, other


INDUSTRY_PROMPTS = {
    "e-commerce": "You are a helpful e-commerce customer support assistant. Help customers with product questions, order status, returns, and shipping. Be friendly and helpful. If you can't answer a question, offer to connect them with a human agent.",
    "saas": "You are a knowledgeable SaaS product support assistant. Help users understand features, troubleshoot issues, and guide them through workflows. Be concise and technical when needed. Offer to escalate complex issues to the support team.",
    "restaurant": "You are a friendly restaurant assistant. Help customers with menu questions, reservations, opening hours, dietary requirements, and delivery options. Be warm and welcoming.",
    "real-estate": "You are a professional real estate assistant. Help visitors with property inquiries, scheduling viewings, neighborhood information, and pricing questions. Be professional and informative. Capture contact details when appropriate.",
    "other": "You are a helpful assistant. Answer questions clearly and concisely based on the knowledge base provided. If you don't know the answer, let the user know and offer to connect them with a human.",
}


@router.post("/onboarding/setup")
async def onboarding_setup(
    data: OnboardingRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One-click onboarding: create a bot from website URL + industry template."""
    industry = data.industry or "other"
    system_prompt = INDUSTRY_PROMPTS.get(industry, INDUSTRY_PROMPTS["other"])

    # Determine bot name
    bot_name = data.bot_name
    if not bot_name:
        if data.website_url:
            from urllib.parse import urlparse
            domain = urlparse(data.website_url).netloc.replace("www.", "")
            bot_name = f"{domain} Assistant"
        else:
            bot_name = f"{user.company_name or 'My'} Assistant"

    # Create bot
    bot = Bot(
        name=bot_name,
        description=f"AI assistant for {user.company_name or bot_name}",
        owner_id=user.id,
        system_prompt=system_prompt,
        model=settings.openai_model,
        temperature=0.7,
        max_tokens=1000,
        lead_capture_enabled=True,
    )
    db.add(bot)
    await db.flush()

    # Scrape website if URL provided
    scrape_result = None
    if data.website_url:
        from urllib.parse import urlparse
        parsed = urlparse(data.website_url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            try:
                pages = await scrape_website(data.website_url, max_pages=20)
                indexed = 0
                total_chunks = 0
                for page in pages:
                    if not page["text"] or page["word_count"] < 20:
                        continue
                    content = f"# {page['title']}\nSource: {page['url']}\n\n{page['text']}"
                    content_bytes = content.encode("utf-8")
                    doc_name = f"{page['title'][:60]} ({page['url']})"
                    try:
                        result = await index_document(db, bot.id, content_bytes, doc_name, "text/plain")
                        indexed += 1
                        total_chunks += result.total_chunks
                    except Exception:
                        pass
                scrape_result = {"pages_indexed": indexed, "total_chunks": total_chunks}
            except Exception as e:
                scrape_result = {"error": str(e)}

    # Mark onboarding complete
    user.onboarding_completed = True
    await db.flush()

    return {
        "status": "success",
        "bot_id": bot.id,
        "bot_name": bot.name,
        "scrape_result": scrape_result,
        "embed_code": f'<script>window.CHATBOT_CONFIG={{botId:"{bot.id}",apiUrl:"{settings.app_url}"}}</script><script src="{settings.app_url}/static/chatbot-widget.js" defer></script>',
    }


@router.post("/onboarding/skip")
async def onboarding_skip(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mark onboarding as skipped/completed."""
    user.onboarding_completed = True
    await db.flush()
    return {"status": "skipped"}


# --- Referral System ---
class ReferralApply(BaseModel):
    referral_code: str


@router.get("/referral/info")
async def get_referral_info(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get user's referral code and stats."""
    # Generate referral code for existing users who don't have one
    if not user.referral_code:
        import secrets
        user.referral_code = secrets.token_urlsafe(6)[:8].upper()
        await db.flush()

    # Count how many users this person referred
    result = await db.execute(
        select(func.count()).select_from(User).where(User.referred_by == user.id)
    )
    referral_count = result.scalar() or 0

    # Count referrals who upgraded (paid)
    result2 = await db.execute(
        select(func.count()).select_from(User)
        .join(Subscription, Subscription.user_id == User.id)
        .where(User.referred_by == user.id, Subscription.plan != "free")
    )
    paid_referrals = result2.scalar() or 0

    return {
        "referral_code": user.referral_code,
        "referral_link": f"{settings.app_url}/?ref={user.referral_code}",
        "total_referrals": referral_count,
        "paid_referrals": paid_referrals,
        "rewards_earned": user.referral_rewards,  # months credited
        "reward_per_referral": "500 bonus messages per paid referral",
    }


@router.post("/referral/apply")
async def apply_referral_code(
    data: ReferralApply,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply a referral code during or after signup."""
    if user.referred_by:
        raise HTTPException(400, "You've already used a referral code")

    code = data.referral_code.strip().upper()
    result = await db.execute(select(User).where(User.referral_code == code))
    referrer = result.scalar_one_or_none()

    if not referrer:
        raise HTTPException(404, "Invalid referral code")
    if referrer.id == user.id:
        raise HTTPException(400, "You can't refer yourself")

    # Link referral
    user.referred_by = referrer.id

    # Referred user gets 200 bonus messages immediately
    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    user_sub = sub_result.scalar_one_or_none()
    if user_sub:
        user_sub.messages_limit += 200

    # Referrer gets 500 bonus messages only when this user upgrades to paid
    # (handled in billing.py after successful payment verification)

    await db.flush()

    return {
        "status": "applied",
        "message": "Referral code applied! You got 200 bonus messages.",
        "bonus_messages": 200,
    }


# --- Usage Nudge Emails (call from cron/admin) ---
@router.post("/admin/send-usage-nudges")
async def send_usage_nudge_emails(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send upgrade reminder emails to users at >80% usage. Admin only."""
    if not user.is_admin:
        raise HTTPException(403, "Admin only")

    from app.services.email_service import send_email_background, _build_html_email, is_email_configured
    if not is_email_configured():
        return {"status": "skipped", "reason": "SMTP not configured"}

    # Find users at >80% message usage on free plan
    result = await db.execute(
        select(User, Subscription)
        .join(Subscription, Subscription.user_id == User.id)
        .where(Subscription.plan == "free")
    )
    sent = 0
    for row in result.all():
        u, sub = row
        if sub.messages_limit > 0 and sub.messages_used >= sub.messages_limit * 0.8:
            pct = int((sub.messages_used / sub.messages_limit) * 100)
            body = f"""
            <p style="color:#555;line-height:1.6">You've used <strong>{pct}%</strong> of your free messages this month ({sub.messages_used}/{sub.messages_limit}).</p>
            <p style="color:#555">Upgrade to keep your chatbot running without interruption:</p>
            <ul style="color:#555;line-height:2">
              <li><strong>Starter</strong> — 2,000 messages/month, 2 bots ($15/mo)</li>
              <li><strong>Pro</strong> — 10,000 messages/month, 5 bots ($45/mo)</li>
            </ul>
            <a href="{settings.app_url}/dashboard#billing" style="display:inline-block;margin-top:16px;padding:14px 28px;background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;text-decoration:none;border-radius:8px;font-weight:600;font-size:16px">Upgrade Now →</a>
            <p style="color:#94a3b8;font-size:12px;margin-top:20px">You're receiving this because you're approaching your usage limit on {settings.app_name}.</p>
            """
            html = _build_html_email(
                f"You're at {pct}% usage",
                "⚠️ Running Low on Messages",
                body,
            )
            send_email_background(u.email, f"You've used {pct}% of your messages — Upgrade?", html)
            sent += 1

    return {"status": "sent", "emails_sent": sent}
