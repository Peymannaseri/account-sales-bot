import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:ADMIN_USAGE_TOKEN")
os.environ.setdefault("ADMIN_IDS", "911000")
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="account-bot-admin-usage-")

import bot  # noqa: E402

GB = 1024 ** 3


def status(**extra):
    base = {
        "total_bytes": 10 * GB, "used_bytes": 4 * GB, "remaining_bytes": 6 * GB,
        "expiry_ms": 1, "remaining_days_float": 2.5, "active": True,
        "waiting_first_use": False, "enabled": True,
    }
    base.update(extra)
    return base


class AdminUsageTests(unittest.IsolatedAsyncioTestCase):
    def test_v2ray_volume_and_time(self):
        text = bot._admin_v2ray_usage_text(status())
        self.assertIn("6.00 GB", text)
        self.assertIn("2 روز و 12 ساعت", text)

    def test_v2ray_unlimited(self):
        text = bot._admin_v2ray_usage_text(status(
            total_bytes=0, remaining_bytes=0, expiry_ms=0, remaining_days_float=0))
        self.assertEqual(text.count("نامحدود"), 3)

    async def test_server_error_becomes_warning(self):
        with patch.object(bot, "XUIClient"), patch.object(
                bot, "run_blocking_retry", new=AsyncMock(side_effect=RuntimeError("down"))):
            text = await bot._admin_usage_text("v2ray", "u1", {})
        self.assertIn("⚠️", text)

    async def test_missing_openvpn_user(self):
        with patch.object(bot, "run_blocking_retry", new=AsyncMock(return_value={"found": False})):
            text = await bot._admin_usage_text("openvpn", "u1", {})
        self.assertIn("پیدا نشد", text)


if __name__ == "__main__":
    unittest.main()
