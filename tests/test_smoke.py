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


if __name__ == "__main__":
    unittest.main()
