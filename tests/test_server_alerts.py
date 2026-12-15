import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:ALERT_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-alerts-"))

import bot
import server_alerts


class TrackerTests(unittest.TestCase):
    def test_down_reminder_and_recovery(self):
        t = server_alerts.ServerAlertTracker(reminder_seconds=100)
        self.assertIsNone(t.update("x", True, 0))
        self.assertEqual(t.update("x", False, 10), ("down", 0.0))
        self.assertIsNone(t.update("x", False, 60))
        self.assertEqual(t.update("x", False, 120), ("still_down", 110.0))
        self.assertIsNone(t.update("x", False, 130))
        self.assertEqual(t.update("x", True, 200), ("recovered", 190.0))
        self.assertIsNone(t.update("x", True, 300))

    def test_forget_resets_state(self):
        t = server_alerts.ServerAlertTracker()
        t.update("x", False, 1)
        t.forget("x")
        self.assertFalse(t.is_down("x"))


class CheckTests(unittest.IsolatedAsyncioTestCase):
    async def run_check(self, probes, tracker, enabled=("openvpn", "v2ray")):
        app = SimpleNamespace(bot=object())
        notify = AsyncMock()
        snaps = iter(probes)
        async def snapshot():
            return {"service_health": next(snaps)}, {}
        with patch.object(bot, "live_health_snapshot", snapshot), \
             patch.object(bot, "notify_admins", notify), \
             patch.object(bot, "service_sales_enabled", lambda s: s in enabled), \
             patch.object(bot.asyncio, "sleep", AsyncMock()):
            sent = await bot._server_alert_check(app, tracker=tracker, now=1000.0)
        return sent, notify

    async def test_blip_is_ignored_but_real_outage_alerts_once(self):
        up = {"mikrotik": {"ok": True}, "xui": {"ok": True}}
        down = {"mikrotik": {"ok": True}, "xui": {"ok": False, "detail": "timeout"}}
        tracker = server_alerts.ServerAlertTracker()
        sent, notify = await self.run_check([down, up], tracker)  # recovered on the re-check
        self.assertEqual(sent, [])
        notify.assert_not_awaited()
        sent, notify = await self.run_check([down, down], tracker)
        self.assertEqual(sent, ["down"])
        self.assertIn("3x-ui", notify.await_args.args[1])
        sent, _ = await self.run_check([down, down], tracker)
        self.assertEqual(sent, [])  # no spam while it stays down
        sent, notify = await self.run_check([up], tracker)
        self.assertEqual(sent, ["recovered"])

    async def test_disabled_service_is_never_reported(self):
        down = {"mikrotik": {"ok": False, "detail": "x"}, "xui": {"ok": True}}
        sent, notify = await self.run_check([down], server_alerts.ServerAlertTracker(), enabled=("v2ray",))
        self.assertEqual(sent, [])
        notify.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
