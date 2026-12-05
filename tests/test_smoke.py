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


if __name__ == "__main__":
    unittest.main()
