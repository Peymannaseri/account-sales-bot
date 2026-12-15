import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:WINBACK_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-winback-"))

import bot
import discount_codes
import storage
import tutorial_support
import winback

DAY = 86_400


class TutorialTests(unittest.TestCase):
    def test_v2ray_has_qr_step_and_override_applies(self):
        titles = [t for t, _b in tutorial_support._steps("v2ray", "android")]
        self.assertIn("اتصال سریع با QR کد", titles)
        key = "tut:v2ray:android:install"
        with patch.object(tutorial_support, "_CONTENT", storage.get_content):
            storage.set_content(key, "متن جدید {links}")
            body = tutorial_support._steps("v2ray", "android")[0][1]
            self.assertTrue(body.startswith("متن جدید"))
            self.assertIn("v2rayNG", body)
            storage.set_content(key, "")
            self.assertNotIn("متن جدید", tutorial_support._steps("v2ray", "android")[0][1])

    def test_every_editable_key_fits_a_button(self):
        for svc in tutorial_support.SERVICES:
            for os_key in tutorial_support.OS_LABELS:
                for key, _title, _text in tutorial_support.editable_items(svc, os_key):
                    self.assertLessEqual(len(f"cnt|all|{key}".encode()), 64)
                    bot._content_item(key)


class WinbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = time.time()
        self.app = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        patcher = patch.object(bot, "service_sales_enabled", lambda s: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def account(self, tg_id, **data):
        storage.upsert_account(tg_id, "v2ray", f"wb-{tg_id}", **data)
        return winback.candidates()

    async def run_one(self, tg_id, days_ago, now=None, **status):
        now = now or self.now
        status = {"expiry_ms": int((self.now - days_ago * DAY) * 1000), "total_bytes": 0, **status}
        with patch.object(bot, "run_blocking_retry", AsyncMock(return_value=status)):
            return await bot._winback_one(
                self.app, tg_id, winback.candidates()[tg_id], winback.config(), now
            )

    async def test_two_messages_with_personal_codes_then_silence(self):
        self.account(930001, is_test=True)
        self.assertEqual(await self.run_one(930001, 1), "not_due")
        self.assertEqual(await self.run_one(930001, 4), "sent1")
        self.assertEqual(await self.run_one(930001, 4), "duplicate")
        sent = self.app.bot.send_message.await_args.kwargs
        code = sent["text"].split("<code>")[1].split("</code>")[0]
        data = [r[0].callback_data for r in sent["reply_markup"].inline_keyboard]
        self.assertEqual([d.split("|")[1] for d in data], ["renew", "buy"])
        self.assertTrue(all(len(d.encode()) <= 64 for d in data))
        args = dict(action="buy", service="v2ray", price_toman=100_000)
        self.assertEqual(discount_codes.validate(code, tg_id=930001, **args)["discount_toman"], 10_000)
        self.assertFalse(discount_codes.validate(code, tg_id=930002, **args)["ok"])
        self.assertFalse(discount_codes.has_usable_code("buy", tg_id=930002))
        self.assertNotIn(code, [c["code"] for c in discount_codes.list_codes(0, 100)[0]])
        later = self.now + 7 * DAY
        self.assertEqual(await self.run_one(930001, 4, now=later), "sent2")
        self.assertEqual(await self.run_one(930001, 4, now=later), "duplicate")

    async def test_active_renewed_and_long_gone_customers_get_nothing(self):
        self.account(930010, is_test=True)
        self.assertEqual(await self.run_one(930010, -5), "active")
        self.account(930011, is_test=True)
        storage.record_transaction({"tg_id": 930011, "order_id": "wb-buy", "action": "buy",
                                    "service": "v2ray", "gateway_toman": 1000, "base_price_toman": 1000})
        self.assertEqual(await self.run_one(930011, 4), "bought")
        self.account(930012, is_test=True)
        self.assertEqual(await self.run_one(930012, 60), "not_due")
        self.app.bot.send_message.assert_not_awaited()

    async def test_one_active_account_silences_the_campaign(self):
        storage.upsert_account(930020, "v2ray", "old", is_test=True)
        storage.upsert_account(930020, "v2ray", "new", is_test=False)
        states = {"old": {"expiry_ms": int((self.now - 4 * DAY) * 1000)}, "new": {"expiry_ms": 0}}

        async def status(func, identifier, **kwargs):
            return states[identifier]

        with patch.object(bot, "run_blocking_retry", status):
            result = await bot._winback_one(
                self.app, 930020, winback.candidates()[930020], winback.config(), self.now
            )
        self.assertEqual(result, "active")

    async def test_disabled_by_default_and_admin_validates_days(self):
        self.assertEqual(await bot._run_winback(self.app), {})
        message = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(user_data={})
        await bot.save_admin_text(message, context, {"kind": "winback_edit", "field": "days1"}, "20")
        self.assertEqual(winback.config()["days1"], 3)


if __name__ == "__main__":
    unittest.main()
