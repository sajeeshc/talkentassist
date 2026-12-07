"""Webhook service — fires HTTP POST to configured URLs on events."""
import asyncio
import httpx
from datetime import datetime, timezone


async def fire_webhook(url: str, event: str, payload: dict):
    """Send a webhook POST request (fire-and-forget, non-blocking)."""
    if not url:
        return

    data = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    }

    try:
        from app.services.scraper_service import validate_public_url
        safe_url = validate_public_url(url)
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(safe_url, json=data, headers={
                "Content-Type": "application/json",
                "User-Agent": "TalkentAssist-Webhook/1.0",
            })
    except Exception as e:
        print(f"[WEBHOOK] Failed to deliver to {url}: {e}")


def fire_webhook_background(url: str, event: str, payload: dict):
    """Schedule webhook delivery in background (doesn't block the request)."""
    if not url:
        return
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(fire_webhook(url, event, payload))
        else:
            asyncio.run(fire_webhook(url, event, payload))
    except RuntimeError:
        # No running event loop — skip
        pass
