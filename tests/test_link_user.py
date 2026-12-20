import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:LINK_USER_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-link-"))

import bot
import storage


class LinkUserCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_linkuser_saves_the_account(self):
        status = SimpleNamespace(edit_text=AsyncMock())
        message = SimpleNamespace(reply_text=AsyncMock(return_value=status))
        update = SimpleNamespace(effective_user=SimpleNamespace(id=910001), message=message)
        context = SimpleNamespace(args=["424242", "linked_user"])
        info = {"found": True, "matched_name": "linked_user", "password": "pw123456", "profile": "p10"}
        with patch.object(bot, "run_blocking_retry", AsyncMock(return_value=info)):
            await bot.admin_link_user(update, context)
        text = status.edit_text.await_args.args[0]
        self.assertIn("✅", text, text)  # a NameError used to surface here as "❌ خطا ..."
        rows = [a for a in storage.list_accounts(424242, "openvpn") if a["identifier"] == "linked_user"]
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
