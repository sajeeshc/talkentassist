"""Smoke tests for Talkent Assist API routes and security guards."""
import os
import tempfile
import unittest
from pathlib import Path

# Use an isolated temp SQLite database before importing app modules.
_TEST_DB = Path(tempfile.gettempdir()) / "talkent_smoke_test.db"
if _TEST_DB.exists():
    _TEST_DB.unlink()

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB.as_posix()}"
os.environ["APP_ENV"] = "development"

from fastapi.testclient import TestClient
from app.main import app


class SmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._client_cm = TestClient(app)
        cls.client = cls._client_cm.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._client_cm.__exit__(None, None, None)
        if _TEST_DB.exists():
            try:
                _TEST_DB.unlink()
            except OSError:
                pass

    def test_health_endpoint(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "healthy")

    def test_billing_plans(self):
        resp = self.client.get("/api/billing/plans")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        plans = data.get("plans", data)
        if isinstance(plans, list):
            keys = {p.get("id") or p.get("key") or p.get("name", "").lower() for p in plans}
        else:
            keys = set(plans.keys())
        self.assertTrue({"free", "starter", "pro", "business", "enterprise"}.issubset(keys))

    def test_whatsapp_debug_endpoints_require_admin(self):
        self.assertIn(self.client.get("/api/webhooks/whatsapp/debug").status_code, (401, 403))
        self.assertIn(self.client.get("/api/webhooks/whatsapp/test-send?to=919876543210").status_code, (401, 403))

    def test_whatsapp_webhook_rejects_bad_verify_token(self):
        resp = self.client.get(
            "/api/webhooks/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "wrong-token", "hub.challenge": "1234"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_auth_bot_crud_and_non_admin_blocked(self):
        reg = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": "10.0.0.1"},
            json={
                "email": "smoke@example.com",
                "password": "Password123!",
                "company_name": "Smoke Co",
            },
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        bot = self.client.post(
            "/api/bots/",
            headers=headers,
            json={"name": "Smoke Bot", "description": "Test bot"},
        )
        self.assertEqual(bot.status_code, 200, bot.text)

        bots = self.client.get("/api/bots/", headers=headers)
        self.assertEqual(bots.status_code, 200)
        self.assertEqual(len(bots.json()), 1)

        # Authenticated non-admin must still be rejected from WhatsApp debug endpoints
        self.assertEqual(self.client.get("/api/webhooks/whatsapp/debug", headers=headers).status_code, 403)
        self.assertEqual(
            self.client.get("/api/webhooks/whatsapp/test-send?to=919876543210", headers=headers).status_code,
            403,
        )

    def test_demo_scrape_ssrf_and_unknown_site(self):
        bad_local = self.client.post("/api/chat/demo/scrape", json={"url": "http://127.0.0.1:8000"})
        self.assertEqual(bad_local.status_code, 400)

        bad_localhost = self.client.post("/api/chat/demo/scrape", json={"url": "http://localhost:8000"})
        self.assertEqual(bad_localhost.status_code, 400)

        missing_site = self.client.post(
            "/api/chat/demo",
            json={"message": "Hello", "site_id": "nonexistent123"},
        )
        self.assertEqual(missing_site.status_code, 404)

    def test_scheduled_whatsapp_broadcast_and_cancel(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import update
        from app.database import async_session
        from app.models.subscription import Subscription

        reg = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": "10.0.0.2"},
            json={
                "email": "sched@example.com",
                "password": "Password123!",
                "company_name": "Sched Co",
            },
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        user_id = reg.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Grant broadcast quota directly in test DB (independent of .env billing keys)
        async def _grant_quota():
            async with async_session() as db:
                await db.execute(
                    update(Subscription)
                    .where(Subscription.user_id == user_id)
                    .values(plan="starter", broadcast_limit=250, broadcast_used=0)
                )
                await db.commit()

        asyncio.run(_grant_quota())

        # Create bot and connect WhatsApp fields
        bot = self.client.post("/api/bots/", headers=headers, json={"name": "WA Bot"})
        self.assertEqual(bot.status_code, 200, bot.text)
        bot_id = bot.json()["id"]

        upd = self.client.put(
            f"/api/bots/{bot_id}",
            headers=headers,
            json={
                "whatsapp_phone_id": "1234567890",
                "whatsapp_api_token": "fake-token",
                "whatsapp_verify_token": "verify-123",
                "whatsapp_connected": True,
            },
        )
        self.assertEqual(upd.status_code, 200, upd.text)

        # Reject past schedule
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        bad_sched = self.client.post(
            f"/api/whatsapp/{bot_id}/broadcast",
            headers=headers,
            json={
                "template_name": "hello_world",
                "language": "en",
                "recipients": [{"phone": "919895243772", "params": []}],
                "scheduled_at": past,
            },
        )
        self.assertEqual(bad_sched.status_code, 400)

        # Schedule in future -> reserves quota
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        ok_sched = self.client.post(
            f"/api/whatsapp/{bot_id}/broadcast",
            headers=headers,
            json={
                "template_name": "hello_world",
                "language": "en",
                "recipients": [{"phone": "919895243772", "params": []}],
                "scheduled_at": future,
            },
        )
        self.assertEqual(ok_sched.status_code, 200, ok_sched.text)
        data = ok_sched.json()
        self.assertEqual(data["status"], "scheduled")
        self.assertEqual(data["broadcast_used"], 1)
        bc_id = data["broadcast_id"]

        # Cancel scheduled -> refunds quota
        cancel = self.client.post(f"/api/whatsapp/{bot_id}/broadcast/{bc_id}/cancel", headers=headers)
        self.assertEqual(cancel.status_code, 200, cancel.text)
        self.assertEqual(cancel.json()["status"], "cancelled")
        self.assertEqual(cancel.json()["broadcast_used"], 0)

    def test_idor_conversation_and_livechat_resolve_blocked(self):
        import asyncio
        from app.database import async_session
        from app.models.conversation import Conversation

        # User A creates bot + conversation
        reg_a = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": "10.0.0.3"},
            json={"email": "owner_a@example.com", "password": "Password123!", "company_name": "A"},
        )
        self.assertEqual(reg_a.status_code, 200, reg_a.text)
        headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
        bot_a = self.client.post("/api/bots/", headers=headers_a, json={"name": "Bot A"}).json()

        async def _create_conv():
            async with async_session() as db:
                conv = Conversation(bot_id=bot_a["id"], session_id="sess-a-1", channel="web", status="waiting")
                db.add(conv)
                await db.commit()
                await db.refresh(conv)
                return conv.id

        conv_id = asyncio.run(_create_conv())

        # User B tries to read or resolve User A's conversation
        reg_b = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": "10.0.0.4"},
            json={"email": "attacker_b@example.com", "password": "Password123!", "company_name": "B"},
        )
        self.assertEqual(reg_b.status_code, 200, reg_b.text)
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

        self.assertEqual(self.client.get(f"/api/conversations/{conv_id}", headers=headers_b).status_code, 404)
        self.assertEqual(self.client.post(f"/api/livechat/resolve/{conv_id}", headers=headers_b).status_code, 403)

        # Owner A can read and resolve their own conversation
        self.assertEqual(self.client.get(f"/api/conversations/{conv_id}", headers=headers_a).status_code, 200)
        self.assertEqual(self.client.post(f"/api/livechat/resolve/{conv_id}", headers=headers_a).status_code, 200)

    def test_bot_scrape_ssrf_blocked(self):
        reg = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": "10.0.0.5"},
            json={"email": "ssrf@example.com", "password": "Password123!", "company_name": "SSRF"},
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        bot_id = self.client.post("/api/bots/", headers=headers, json={"name": "SSRF Bot"}).json()["id"]

        for bad_url in ("http://127.0.0.1:8000", "http://169.254.169.254/latest/meta-data"):
            res = self.client.post(f"/api/bots/{bot_id}/scrape-url", headers=headers, json={"url": bad_url})
            self.assertEqual(res.status_code, 400, f"Expected 400 for {bad_url}, got {res.status_code}")

    def test_whatsapp_webhook_hmac_signature_when_secret_set(self):
        import hashlib
        import hmac
        from app.config import get_settings

        settings = get_settings()
        orig = settings.whatsapp_app_secret
        settings.whatsapp_app_secret = "test-meta-secret"
        try:
            payload = b'{"entry":[]}'
            # Missing / bad signature -> 403
            self.assertEqual(self.client.post("/api/webhooks/whatsapp", content=payload).status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/api/webhooks/whatsapp",
                    content=payload,
                    headers={"X-Hub-Signature-256": "sha256=bad"},
                ).status_code,
                403,
            )
            # Valid signature -> 200
            sig = "sha256=" + hmac.new(b"test-meta-secret", payload, hashlib.sha256).hexdigest()
            self.assertEqual(
                self.client.post(
                    "/api/webhooks/whatsapp",
                    content=payload,
                    headers={"X-Hub-Signature-256": sig},
                ).status_code,
                200,
            )
        finally:
            settings.whatsapp_app_secret = orig


if __name__ == "__main__":
    unittest.main()
