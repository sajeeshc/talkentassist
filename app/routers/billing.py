import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    import stripe
except ImportError:  # pragma: no cover - surfaced as a configuration error at runtime
    stripe = None

from app.services.email_service import notify_payment_received

try:
    import razorpay
except ImportError:  # pragma: no cover - surfaced as a configuration error at runtime
    razorpay = None

from app.database import get_db
from app.config import get_settings
from app.schemas.subscription import (
    RazorpayPaymentVerify,
    SubscriptionResponse,
    SubscriptionUpgrade,
    PaymentHistoryResponse,
    PaymentHistoryListResponse,
    AdminPaymentHistoryResponse,
    SubscriptionEventResponse,
    SubscriptionHistoryResponse,
)
from app.models.subscription import Subscription, PLANS
from app.models.payment import PaymentHistory
from app.models.subscription_event import SubscriptionEvent
from app.middleware.auth import get_current_user
from app.models.user import User

router = APIRouter(prefix="/api/billing", tags=["Billing"])
settings = get_settings()

# Caches for provider plan/price IDs created dynamically from PLANS.
_stripe_prices: dict[str, str] = {}
_razorpay_plans: dict[str, str] = {}


def _has_real_value(value: str, required_prefix: str | None = None) -> bool:
    if not value:
        return False
    lowered = value.lower()
    if "your" in lowered or "change-me" in lowered:
        return False
    return not required_prefix or value.startswith(required_prefix)


def is_stripe_configured() -> bool:
    """Check if Stripe secret key is configured."""
    return _has_real_value(settings.stripe_secret_key, "sk_")


def is_razorpay_configured() -> bool:
    """Check if Razorpay key pair is configured."""
    return _has_real_value(settings.razorpay_key_id, "rzp_") and _has_real_value(settings.razorpay_key_secret)


def billing_provider() -> str:
    """Razorpay is preferred when both providers are configured."""
    if is_razorpay_configured():
        return "razorpay"
    if is_stripe_configured():
        return "stripe"
    return "dev"


def init_stripe():
    """Initialize Stripe with API key."""
    if stripe is None:
        raise HTTPException(status_code=503, detail="Stripe SDK is not installed. Run pip install -r requirements.txt")
    if not is_stripe_configured():
        print("[BILLING] Stripe is not configured. Add STRIPE_SECRET_KEY to .env")
        raise HTTPException(
            status_code=503,
            detail="Payment gateway is temporarily unavailable. Please try again shortly or contact support.",
        )
    stripe.api_key = settings.stripe_secret_key


def init_razorpay():
    """Create a Razorpay API client."""
    if razorpay is None:
        raise HTTPException(status_code=503, detail="Payment gateway is temporarily unavailable. Please contact support.")
    if not is_razorpay_configured():
        print("[BILLING] Razorpay is not configured. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to .env")
        raise HTTPException(
            status_code=503,
            detail="Payment gateway is temporarily unavailable. Please try again shortly or contact support.",
        )
    return razorpay.Client(auth=(settings.razorpay_key_id, settings.razorpay_key_secret))


def plan_amount_subunits(plan_key: str) -> int:
    """Return amount in the smallest currency unit used by payment gateways."""
    plan = PLANS[plan_key]
    return int(round(float(plan["price"]) * 100))


def apply_plan(subscription: Subscription, plan_key: str, provider_subscription_id: str | None = None):
    plan_config = PLANS[plan_key]
    now = datetime.now(timezone.utc)
    subscription.plan = plan_key
    subscription.status = "active"
    subscription.messages_limit = plan_config["messages_limit"]
    subscription.bots_limit = plan_config["bots_limit"]
    subscription.knowledge_chunks_limit = plan_config["knowledge_chunks_limit"]
    subscription.broadcast_limit = plan_config.get("broadcast_limit", 0)
    subscription.messages_used = 0
    subscription.broadcast_used = 0
    subscription.current_period_start = now
    subscription.current_period_end = now + timedelta(days=30)
    if provider_subscription_id:
        subscription.stripe_subscription_id = provider_subscription_id


def reset_to_free(subscription: Subscription, status: str = "cancelled"):
    subscription.plan = "free"
    subscription.status = status
    subscription.messages_limit = PLANS["free"]["messages_limit"]
    subscription.bots_limit = PLANS["free"]["bots_limit"]
    subscription.knowledge_chunks_limit = PLANS["free"]["knowledge_chunks_limit"]
    subscription.broadcast_limit = PLANS["free"].get("broadcast_limit", 0)
    subscription.cancelled_at = None  # Clear cancellation when downgraded to free
    subscription.stripe_subscription_id = None  # Clear provider subscription ID


REFERRAL_REWARD_MESSAGES = 500


async def reward_referrer_for_upgrade(db: AsyncSession, upgraded_user_id: str, plan_key: str):
    """Give the referrer bonus messages the first time a referred user upgrades to a paid plan.

    Idempotent per referred user via referral_reward_claimed, so repeated upgrades (or
    upgrade -> downgrade -> upgrade) never reward the same referral twice, while keeping
    referred_by intact so referral stats stay accurate.
    """
    if plan_key == "free":
        return

    from app.models.user import User as UserModel

    user = (await db.execute(select(UserModel).where(UserModel.id == upgraded_user_id))).scalar_one_or_none()
    if not user or not user.referred_by or user.referral_reward_claimed:
        return
    if user.referred_by == user.id:  # guard against self-referral farming
        return

    referrer = (await db.execute(select(UserModel).where(UserModel.id == user.referred_by))).scalar_one_or_none()
    if not referrer:
        return

    referrer_sub = (await db.execute(select(Subscription).where(Subscription.user_id == referrer.id))).scalar_one_or_none()
    if referrer_sub:
        referrer_sub.messages_limit += REFERRAL_REWARD_MESSAGES
    referrer.referral_rewards += 1
    user.referral_reward_claimed = True


async def record_subscription_event(
    db: AsyncSession,
    user_id: str,
    event_type: str,
    from_plan: str | None,
    to_plan: str | None,
    status: str,
    description: str | None = None,
):
    """Record a subscription lifecycle event."""
    event = SubscriptionEvent(
        user_id=user_id,
        event_type=event_type,
        from_plan=from_plan,
        to_plan=to_plan,
        status=status,
        description=description,
    )
    db.add(event)
    await db.flush()
    return event


def get_or_create_stripe_price(plan_key: str) -> str:
    """Get or create a Stripe price for a plan."""
    if plan_key in _stripe_prices:
        return _stripe_prices[plan_key]

    plan = PLANS.get(plan_key)
    if not plan or plan["price"] == 0:
        raise HTTPException(status_code=400, detail="Invalid plan for payment")

    init_stripe()

    product_name = f"Talkent Assist {plan['name']} Plan"

    try:
        products = stripe.Product.search(query=f"name:'{product_name}'", limit=1)
        if products.data:
            product = products.data[0]
        else:
            product = stripe.Product.create(name=product_name, description=", ".join(plan["features"][:3]))
    except stripe.error.StripeError:
        product = stripe.Product.create(name=product_name, description=", ".join(plan["features"][:3]))

    prices = stripe.Price.list(product=product.id, active=True, limit=10)
    target_amount = plan_amount_subunits(plan_key)
    matching_price = None
    for p in prices.data:
        if p.unit_amount == target_amount and p.recurring and p.recurring.interval == "month":
            matching_price = p
            break

    if matching_price:
        price = matching_price
    else:
        price = stripe.Price.create(
            product=product.id,
            unit_amount=target_amount,
            currency="inr",
            recurring={"interval": "month"},
        )

    _stripe_prices[plan_key] = price.id
    return price.id


def get_or_create_razorpay_plan(plan_key: str) -> str:
    """Get configured Razorpay plan ID or create one dynamically."""
    configured_id = getattr(settings, f"razorpay_plan_{plan_key}", "")
    if configured_id:
        return configured_id

    if plan_key in _razorpay_plans:
        return _razorpay_plans[plan_key]

    plan = PLANS.get(plan_key)
    if not plan or plan["price"] == 0:
        raise HTTPException(status_code=400, detail="Invalid plan for payment")

    client = init_razorpay()
    try:
        razorpay_plan = client.plan.create(
            data={
                "period": "monthly",
                "interval": 1,
                "item": {
                    "name": f"Talkent Assist {plan['name']} Plan",
                    "amount": plan_amount_subunits(plan_key),
                    "currency": settings.razorpay_currency.upper(),
                    "description": ", ".join(plan["features"][:3]),
                },
                "notes": {"app": settings.app_name, "plan": plan_key},
            }
        )
    except razorpay.errors.BadRequestError as e:
        error_msg = str(e)
        if "Authentication failed" in error_msg:
            print("[BILLING] Razorpay authentication failed. Check RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env")
            raise HTTPException(
                status_code=503,
                detail="Payment gateway is temporarily unavailable. Please try again shortly or contact support.",
            )
        raise HTTPException(status_code=400, detail=f"Razorpay error: {error_msg}")
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Payment service error: {str(e)}")

    _razorpay_plans[plan_key] = razorpay_plan["id"]
    return razorpay_plan["id"]


def verify_razorpay_checkout_signature(payment_id: str, subscription_id: str, signature: str) -> bool:
    payload = f"{payment_id}|{subscription_id}".encode("utf-8")
    expected = hmac.new(settings.razorpay_key_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return secrets.compare_digest(expected, signature)


def verify_razorpay_webhook_signature(payload: bytes, signature: str) -> bool:
    expected = hmac.new(settings.razorpay_webhook_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return secrets.compare_digest(expected, signature)


@router.get("/subscription", response_model=SubscriptionResponse)
async def get_subscription(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")

    # A cancelled subscription keeps paid access only until current_period_end.
    # If that date has passed and no reactivation/renewal occurred, downgrade now
    # instead of leaving a stale "will be cancelled" message on an already-expired plan.
    now = datetime.now(timezone.utc)
    if sub.status == "cancelled" and sub.current_period_end and now > sub.current_period_end:
        old_plan = sub.plan
        reset_to_free(sub, status="expired")
        await record_subscription_event(
            db, user.id, "expired", old_plan, "free", "expired",
            description=f"Subscription period ended on {sub.current_period_end.strftime('%Y-%m-%d') if sub.current_period_end else 'unknown date'}; downgraded to Free plan.",
        )
        await db.commit()
        await db.refresh(sub)

    return SubscriptionResponse.model_validate(sub)


@router.get("/subscription/history", response_model=SubscriptionHistoryResponse)
async def get_subscription_history(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get subscription lifecycle events (upgrades, cancellations, etc.)."""
    from sqlalchemy import func
    
    # Get total count
    count_result = await db.execute(
        select(func.count(SubscriptionEvent.id)).where(SubscriptionEvent.user_id == user.id)
    )
    total = count_result.scalar() or 0
    
    # Get events ordered by most recent first
    result = await db.execute(
        select(SubscriptionEvent)
        .where(SubscriptionEvent.user_id == user.id)
        .order_by(SubscriptionEvent.created_at.desc())
        .limit(50)
    )
    events = result.scalars().all()
    
    return SubscriptionHistoryResponse(
        events=[SubscriptionEventResponse.model_validate(e) for e in events],
        total=total
    )


@router.post("/cancel", response_model=SubscriptionResponse)
async def cancel_subscription(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Cancel the current subscription.
    - For paid plans: Cancels with payment provider, keeps access until period end
    - For free plan: Returns error (nothing to cancel)
    """
    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")
    
    if sub.plan == "free":
        raise HTTPException(status_code=400, detail="You are on the free plan. Nothing to cancel.")
    
    if sub.status == "cancelled":
        raise HTTPException(status_code=400, detail="Subscription is already cancelled.")
    
    # Cancel with payment provider
    provider_sub_id = sub.stripe_subscription_id
    if provider_sub_id:
        if provider_sub_id.startswith("razorpay:"):
            # Cancel Razorpay subscription
            razorpay_sub_id = provider_sub_id.replace("razorpay:", "")
            try:
                client = init_razorpay()
                client.subscription.cancel(razorpay_sub_id)
            except Exception as e:
                # Log but don't fail - user may have already cancelled in portal
                print(f"[BILLING] Razorpay cancel error (may be already cancelled): {e}")
        elif is_stripe_configured():
            # Cancel Stripe subscription
            try:
                init_stripe()
                stripe.Subscription.modify(provider_sub_id, cancel_at_period_end=True)
            except Exception as e:
                print(f"[BILLING] Stripe cancel error: {e}")
    
    # Update local subscription status
    sub.status = "cancelled"
    sub.cancelled_at = datetime.now(timezone.utc)
    
    # Record subscription event
    await record_subscription_event(
        db=db,
        user_id=user.id,
        event_type="cancelled",
        from_plan=sub.plan,
        to_plan=None,
        status="cancelled",
        description=f"Subscription cancelled. Access until {sub.current_period_end.strftime('%Y-%m-%d') if sub.current_period_end else 'period end'}."
    )
    
    await db.commit()
    
    return SubscriptionResponse.model_validate(sub)


@router.post("/reactivate", response_model=SubscriptionResponse)
async def reactivate_subscription(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Reactivate a cancelled subscription before the period ends.
    Only works if the subscription was set to cancel at period end.
    """
    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")
    
    if sub.status != "cancelled":
        raise HTTPException(status_code=400, detail="Subscription is not cancelled.")
    
    if sub.plan == "free":
        raise HTTPException(status_code=400, detail="Free plan cannot be reactivated. Choose a paid plan.")
    
    # Check if still within the paid period
    now = datetime.now(timezone.utc)
    if sub.current_period_end and now > sub.current_period_end:
        raise HTTPException(
            status_code=400, 
            detail="Subscription period has ended. Please subscribe to a new plan."
        )
    
    # Reactivate with payment provider
    provider_sub_id = sub.stripe_subscription_id
    if provider_sub_id:
        if provider_sub_id.startswith("razorpay:"):
            # Razorpay doesn't support reactivation via API
            # For development/within period, allow local reactivation
            # In production, they would need to create a new subscription
            if settings.app_env != "development":
                raise HTTPException(
                    status_code=400,
                    detail="Razorpay subscriptions cannot be reactivated. Please subscribe to a new plan."
                )
            # Dev mode: just reactivate locally
        elif is_stripe_configured():
            try:
                init_stripe()
                stripe.Subscription.modify(provider_sub_id, cancel_at_period_end=False)
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Failed to reactivate: {str(e)}")
    
    # Update local subscription status
    sub.status = "active"
    sub.cancelled_at = None
    
    # Record subscription event
    await record_subscription_event(
        db=db,
        user_id=user.id,
        event_type="reactivated",
        from_plan=sub.plan,
        to_plan=sub.plan,
        status="active",
        description=f"Subscription reactivated for {PLANS[sub.plan]['name']} plan."
    )
    
    await db.commit()
    
    return SubscriptionResponse.model_validate(sub)


@router.get("/plans")
async def get_plans():
    return {
        "plans": PLANS,
        "billing_provider": billing_provider(),
        "stripe_configured": is_stripe_configured(),
        "razorpay_configured": is_razorpay_configured(),
        "razorpay_key_id": settings.razorpay_key_id if is_razorpay_configured() else "",
        "currency": settings.razorpay_currency.upper() if is_razorpay_configured() else "USD",
    }


@router.post("/checkout")
async def create_checkout(
    data: SubscriptionUpgrade,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a checkout session with the configured billing provider."""
    if data.plan not in ("starter", "pro", "business", "enterprise"):
        raise HTTPException(status_code=400, detail="Invalid plan")

    provider = billing_provider()
    if provider == "razorpay":
        return await create_razorpay_checkout(data, user, db)
    if provider == "stripe":
        return await create_stripe_checkout(data, user, db)

    print("[BILLING] Billing is not configured. Add Razorpay or Stripe keys to .env")
    raise HTTPException(
        status_code=503,
        detail="Payment gateway is temporarily unavailable. Please try again shortly or contact support.",
    )


async def create_stripe_checkout(data: SubscriptionUpgrade, user: User, db: AsyncSession):
    init_stripe()

    price_id = get_or_create_stripe_price(data.plan)

    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()

    if sub and sub.stripe_customer_id and not sub.stripe_customer_id.startswith("razorpay:"):
        customer_id = sub.stripe_customer_id
    else:
        customer = stripe.Customer.create(email=user.email)
        customer_id = customer.id
        if sub:
            sub.stripe_customer_id = customer_id
            await db.flush()

    session = stripe.checkout.Session.create(
        customer=customer_id,
        payment_method_types=["card"],
        line_items=[{"price": price_id, "quantity": 1}],
        mode="subscription",
        success_url=f"{settings.app_url}/dashboard?upgraded=true",
        cancel_url=f"{settings.app_url}/dashboard?cancelled=true",
        metadata={"user_id": user.id, "plan": data.plan},
    )

    return {"provider": "stripe", "checkout_url": session.url}


async def create_razorpay_checkout(data: SubscriptionUpgrade, user: User, db: AsyncSession):
    client = init_razorpay()
    plan = PLANS[data.plan]
    razorpay_plan_id = get_or_create_razorpay_plan(data.plan)

    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")

    try:
        razorpay_subscription = client.subscription.create(
            data={
                "plan_id": razorpay_plan_id,
                "total_count": settings.razorpay_subscription_total_count,
                "quantity": 1,
                "customer_notify": True,
                "notes": {"user_id": user.id, "plan": data.plan, "email": user.email},
            }
        )
    except razorpay.errors.BadRequestError as e:
        error_msg = str(e)
        if "Authentication failed" in error_msg:
            raise HTTPException(
                status_code=503, 
                detail="Razorpay authentication failed. Please contact support."
            )
        raise HTTPException(status_code=400, detail=f"Payment error: {error_msg}")
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Payment service error: {str(e)}")

    subscription_id = razorpay_subscription["id"]
    sub.status = f"pending_{data.plan}"
    sub.stripe_subscription_id = f"razorpay:{subscription_id}"
    await db.flush()

    return {
        "provider": "razorpay",
        "key_id": settings.razorpay_key_id,
        "subscription_id": subscription_id,
        "plan": data.plan,
        "name": settings.app_name,
        "description": f"{plan['name']} monthly subscription",
        "amount": plan_amount_subunits(data.plan),
        "currency": settings.razorpay_currency.upper(),
        "prefill": {"email": user.email},
    }


@router.post("/razorpay/verify", response_model=SubscriptionResponse)
async def verify_razorpay_payment(
    data: RazorpayPaymentVerify,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Verify Razorpay checkout signature before activating a subscription."""
    if data.plan not in ("starter", "pro", "business", "enterprise"):
        raise HTTPException(status_code=400, detail="Invalid plan")
    if not is_razorpay_configured():
        raise HTTPException(status_code=503, detail="Razorpay is not configured")

    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")

    expected_subscription_ref = f"razorpay:{data.razorpay_subscription_id}"
    expected_pending_status = f"pending_{data.plan}"
    if sub.stripe_subscription_id != expected_subscription_ref or sub.status != expected_pending_status:
        raise HTTPException(status_code=400, detail="Payment does not match the pending subscription")

    verified = verify_razorpay_checkout_signature(
        data.razorpay_payment_id,
        data.razorpay_subscription_id,
        data.razorpay_signature,
    )
    if not verified:
        # Record failed payment
        await record_payment(
            db=db,
            user_id=user.id,
            amount=PLANS[data.plan]["price"],
            currency=settings.razorpay_currency.upper(),
            status="failed",
            plan=data.plan,
            provider="razorpay",
            provider_payment_id=data.razorpay_payment_id,
            provider_subscription_id=data.razorpay_subscription_id,
            failure_reason="Invalid payment signature",
        )
        raise HTTPException(status_code=400, detail="Invalid Razorpay payment signature")

    apply_plan(sub, data.plan, provider_subscription_id=expected_subscription_ref)

    # Record successful payment
    await record_payment(
        db=db,
        user_id=user.id,
        amount=PLANS[data.plan]["price"],
        currency=settings.razorpay_currency.upper(),
        status="success",
        plan=data.plan,
        provider="razorpay",
        provider_payment_id=data.razorpay_payment_id,
        provider_subscription_id=data.razorpay_subscription_id,
        description=f"Subscription to {PLANS[data.plan]['name']} plan",
    )

    # Email payment confirmation
    notify_payment_received(user.email, {
        "plan": data.plan,
        "amount": PLANS[data.plan]["price"],
        "currency": settings.razorpay_currency.upper(),
    })

    # Referral reward: give referrer bonus messages on the referred user's first paid upgrade
    await reward_referrer_for_upgrade(db, user.id, data.plan)

    await db.flush()
    return SubscriptionResponse.model_validate(sub)


@router.post("/webhook")
async def stripe_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Handle Stripe webhook events."""
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    if settings.stripe_webhook_secret and not settings.stripe_webhook_secret.startswith("whsec_your"):
        try:
            init_stripe()
            event = stripe.Webhook.construct_event(payload, sig_header, settings.stripe_webhook_secret)
        except (ValueError, stripe.error.SignatureVerificationError):
            raise HTTPException(status_code=400, detail="Invalid webhook signature")
    elif settings.app_env == "production":
        raise HTTPException(status_code=503, detail="Stripe webhook secret is not configured")
    else:
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid webhook payload")

    event_type = event.get("type") if isinstance(event, dict) else event["type"]
    event_data = event.get("data", {}).get("object", {}) if isinstance(event, dict) else event["data"]["object"]

    if event_type == "checkout.session.completed":
        user_id = event_data.get("metadata", {}).get("user_id")
        plan = event_data.get("metadata", {}).get("plan")

        if user_id and plan:
            result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
            sub = result.scalar_one_or_none()
            if sub:
                apply_plan(sub, plan, provider_subscription_id=event_data.get("subscription"))
                # Record successful Stripe payment
                await record_payment(
                    db=db,
                    user_id=user_id,
                    amount=PLANS.get(plan, {}).get("price", 0),
                    currency="INR",
                    status="success",
                    plan=plan,
                    provider="stripe",
                    provider_payment_id=event_data.get("payment_intent"),
                    provider_subscription_id=event_data.get("subscription"),
                    description=f"Subscription to {PLANS.get(plan, {}).get('name', plan)} plan",
                )
                await reward_referrer_for_upgrade(db, user_id, plan)
                await db.flush()

    elif event_type == "customer.subscription.deleted":
        subscription_id = event_data.get("id")
        if subscription_id:
            result = await db.execute(
                select(Subscription).where(Subscription.stripe_subscription_id == subscription_id)
            )
            sub = result.scalar_one_or_none()
            if sub:
                reset_to_free(sub)
                await db.flush()

    return {"status": "ok"}


@router.post("/razorpay/webhook")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Handle Razorpay subscription webhooks."""
    payload = await request.body()
    sig_header = request.headers.get("x-razorpay-signature", "")

    if settings.razorpay_webhook_secret and "your" not in settings.razorpay_webhook_secret.lower():
        if not sig_header or not verify_razorpay_webhook_signature(payload, sig_header):
            raise HTTPException(status_code=400, detail="Invalid Razorpay webhook signature")
    elif settings.app_env == "production":
        raise HTTPException(status_code=503, detail="Razorpay webhook secret is not configured")

    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    event_type = event.get("event")
    event_payload = event.get("payload", {})
    subscription_entity = event_payload.get("subscription", {}).get("entity", {})
    payment_entity = event_payload.get("payment", {}).get("entity", {})
    subscription_id = subscription_entity.get("id") or payment_entity.get("subscription_id")

    if not subscription_id:
        return {"status": "ignored"}

    result = await db.execute(
        select(Subscription).where(Subscription.stripe_subscription_id == f"razorpay:{subscription_id}")
    )
    sub = result.scalar_one_or_none()
    if not sub:
        return {"status": "ignored"}

    notes = subscription_entity.get("notes", {}) if isinstance(subscription_entity, dict) else {}
    pending_plan = sub.status.removeprefix("pending_") if sub.status.startswith("pending_") else ""
    plan = notes.get("plan") or pending_plan or sub.plan

    if event_type == "subscription.charged" and plan in PLANS:
        apply_plan(sub, plan, provider_subscription_id=f"razorpay:{subscription_id}")
        # Record recurring payment from webhook
        payment_id = payment_entity.get("id")
        amount = payment_entity.get("amount", 0) / 100  # Convert from paise/cents
        currency = payment_entity.get("currency", settings.razorpay_currency).upper()
        await record_payment(
            db=db,
            user_id=sub.user_id,
            amount=amount if amount > 0 else PLANS[plan]["price"],
            currency=currency,
            status="success",
            plan=plan,
            provider="razorpay",
            provider_payment_id=payment_id,
            provider_subscription_id=subscription_id,
            description=f"Recurring payment for {PLANS[plan]['name']} plan",
        )
        await reward_referrer_for_upgrade(db, sub.user_id, plan)
        await db.flush()
    elif event_type in ("subscription.cancelled", "subscription.completed", "subscription.expired"):
        reset_to_free(sub)
        await db.flush()
    elif event_type == "subscription.halted":
        sub.status = "past_due"
        await db.flush()
    elif event_type == "subscription.paused":
        sub.status = "cancelled"
        await db.flush()

    return {"status": "ok"}


@router.post("/upgrade-dev", response_model=SubscriptionResponse)
async def upgrade_dev(
    data: SubscriptionUpgrade,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Development-only: Upgrade plan without payment. Only works when billing is not configured."""
    is_local_app_url = "localhost" in (settings.app_url or "") or "127.0.0.1" in (settings.app_url or "")
    if settings.app_env.lower() != "development" and not is_local_app_url:
        raise HTTPException(
            status_code=403,
            detail="Dev upgrade is allowed only in local development environments.",
        )

    if billing_provider() != "dev":
        raise HTTPException(
            status_code=403,
            detail="Dev upgrade disabled when billing is configured. Use /api/billing/checkout instead.",
        )

    if data.plan not in ("free", "starter", "pro", "business", "enterprise"):
        raise HTTPException(status_code=400, detail="Invalid plan")

    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    sub = result.scalar_one_or_none()

    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")

    apply_plan(sub, data.plan)
    await db.flush()

    # Record dev payment
    await record_payment(
        db=db,
        user_id=user.id,
        amount=PLANS[data.plan]["price"],
        currency="USD",
        status="success",
        plan=data.plan,
        provider="dev",
        description=f"Dev mode upgrade to {PLANS[data.plan]['name']} plan",
    )

    await reward_referrer_for_upgrade(db, user.id, data.plan)

    return SubscriptionResponse.model_validate(sub)


async def record_payment(
    db: AsyncSession,
    user_id: str,
    amount: float,
    currency: str,
    status: str,
    plan: str,
    provider: str,
    provider_payment_id: str | None = None,
    provider_subscription_id: str | None = None,
    description: str | None = None,
    failure_reason: str | None = None,
):
    """Record a payment in the payment history."""
    plan_config = PLANS.get(plan, {})
    payment = PaymentHistory(
        user_id=user_id,
        amount=amount,
        currency=currency,
        status=status,
        plan=plan,
        plan_name=plan_config.get("name", plan.title()),
        provider=provider,
        provider_payment_id=provider_payment_id,
        provider_subscription_id=provider_subscription_id,
        description=description,
        failure_reason=failure_reason,
    )
    db.add(payment)
    await db.flush()
    return payment


@router.get("/payments", response_model=PaymentHistoryListResponse)
async def get_payment_history(
    page: int = 1,
    per_page: int = 20,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get payment history for the current user."""
    from sqlalchemy import func

    offset = (page - 1) * per_page

    # Get total count
    count_result = await db.execute(
        select(func.count(PaymentHistory.id)).where(PaymentHistory.user_id == user.id)
    )
    total = count_result.scalar() or 0

    # Get payments
    result = await db.execute(
        select(PaymentHistory)
        .where(PaymentHistory.user_id == user.id)
        .order_by(PaymentHistory.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    payments = result.scalars().all()

    return PaymentHistoryListResponse(
        payments=[PaymentHistoryResponse.model_validate(p) for p in payments],
        total=total,
        page=page,
        per_page=per_page,
    )


@router.get("/admin/payments")
async def get_all_payments(
    page: int = 1,
    per_page: int = 50,
    user_id: str | None = None,
    status: str | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get all payment history (superadmin only)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    from sqlalchemy import func

    offset = (page - 1) * per_page

    # Build query
    query = select(PaymentHistory, User).join(User, PaymentHistory.user_id == User.id)
    count_query = select(func.count(PaymentHistory.id))

    if user_id:
        query = query.where(PaymentHistory.user_id == user_id)
        count_query = count_query.where(PaymentHistory.user_id == user_id)
    if status:
        query = query.where(PaymentHistory.status == status)
        count_query = count_query.where(PaymentHistory.status == status)

    # Get total count
    count_result = await db.execute(count_query)
    total = count_result.scalar() or 0

    # Get payments with user info
    result = await db.execute(
        query.order_by(PaymentHistory.created_at.desc()).offset(offset).limit(per_page)
    )
    rows = result.all()

    payments = []
    for payment, payment_user in rows:
        payment_data = {
            "id": payment.id,
            "user_id": payment.user_id,
            "user_email": payment_user.email,
            "company_name": payment_user.company_name,
            "amount": payment.amount,
            "currency": payment.currency,
            "status": payment.status,
            "plan": payment.plan,
            "plan_name": payment.plan_name,
            "provider": payment.provider,
            "provider_payment_id": payment.provider_payment_id,
            "description": payment.description,
            "failure_reason": payment.failure_reason,
            "created_at": payment.created_at,
        }
        payments.append(payment_data)

    return {
        "payments": payments,
        "total": total,
        "page": page,
        "per_page": per_page,
    }


@router.get("/admin/payments/{payment_id}")
async def get_payment_detail(
    payment_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get payment detail (superadmin only)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    result = await db.execute(
        select(PaymentHistory, User)
        .join(User, PaymentHistory.user_id == User.id)
        .where(PaymentHistory.id == payment_id)
    )
    row = result.first()

    if not row:
        raise HTTPException(status_code=404, detail="Payment not found")

    payment, payment_user = row

    # Get user's subscription info
    sub_result = await db.execute(
        select(Subscription).where(Subscription.user_id == payment.user_id)
    )
    subscription = sub_result.scalar_one_or_none()

    return {
        "payment": {
            "id": payment.id,
            "amount": payment.amount,
            "currency": payment.currency,
            "status": payment.status,
            "plan": payment.plan,
            "plan_name": payment.plan_name,
            "provider": payment.provider,
            "provider_payment_id": payment.provider_payment_id,
            "provider_subscription_id": payment.provider_subscription_id,
            "description": payment.description,
            "failure_reason": payment.failure_reason,
            "created_at": payment.created_at,
        },
        "user": {
            "id": payment_user.id,
            "email": payment_user.email,
            "company_name": payment_user.company_name,
            "created_at": payment_user.created_at,
        },
        "subscription": {
            "plan": subscription.plan if subscription else None,
            "status": subscription.status if subscription else None,
            "messages_used": subscription.messages_used if subscription else 0,
            "messages_limit": subscription.messages_limit if subscription else 0,
        } if subscription else None,
    }


@router.get("/admin/customers")
async def get_customers(
    page: int = 1,
    per_page: int = 50,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get all customers with payment summary (superadmin only)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    from sqlalchemy import func

    offset = (page - 1) * per_page

    # Get total count of users (excluding admins)
    count_result = await db.execute(
        select(func.count(User.id)).where(User.is_admin == False)
    )
    total = count_result.scalar() or 0

    # Get users with subscription info
    result = await db.execute(
        select(User, Subscription)
        .outerjoin(Subscription, User.id == Subscription.user_id)
        .where(User.is_admin == False)
        .order_by(User.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    rows = result.all()

    customers = []
    for customer, subscription in rows:
        # Get payment stats for this customer
        payment_stats = await db.execute(
            select(
                func.count(PaymentHistory.id).label("total_payments"),
                func.sum(PaymentHistory.amount).label("total_amount"),
            )
            .where(PaymentHistory.user_id == customer.id)
            .where(PaymentHistory.status == "success")
        )
        stats = payment_stats.first()

        customers.append({
            "id": customer.id,
            "email": customer.email,
            "company_name": customer.company_name,
            "created_at": customer.created_at,
            "plan": subscription.plan if subscription else "free",
            "status": subscription.status if subscription else "active",
            "total_payments": stats.total_payments or 0 if stats else 0,
            "total_amount": float(stats.total_amount or 0) if stats else 0,
        })

    return {
        "customers": customers,
        "total": total,
        "page": page,
        "per_page": per_page,
    }
