import io
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:GIFT_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-gift-"))

from openpyxl import load_workbook

import bot
import gift_codes
import sales_report
import storage


class GiftCodeTests(unittest.TestCase):
    def test_card_is_single_use(self):
        (code,) = gift_codes.create_codes(50_000)
        self.assertEqual(gift_codes.redeem(code.lower(), 920001), (50_000, 50_000))
        with self.assertRaises(gift_codes.GiftError):
            gift_codes.redeem(code, 920001)
        with self.assertRaises(gift_codes.GiftError):
            gift_codes.redeem(code, 920002)
        self.assertEqual(storage.wallet_balance(920001), 50_000)
        self.assertEqual(storage.wallet_balance(920002), 0)

    def test_promo_code_once_per_user_until_limit(self):
        gift_codes.create_codes(10_000, code="PROMO1", max_uses=2)
        gift_codes.redeem("PROMO1", 920011)
        with self.assertRaises(gift_codes.GiftError):
            gift_codes.redeem("PROMO1", 920011)
        gift_codes.redeem("PROMO1", 920012)
        with self.assertRaises(gift_codes.GiftError):
            gift_codes.redeem("PROMO1", 920013)

    def test_disabled_code_is_refused(self):
        (code,) = gift_codes.create_codes(10_000)
        gift_codes.toggle(gift_codes.list_codes()[0][0]["id"])
        with self.assertRaises(gift_codes.GiftError):
            gift_codes.redeem(code, 920021)


class SalesReportTests(unittest.TestCase):
    def test_persian_calendar(self):
        self.assertEqual(sales_report.jalali(date(2026, 3, 21)), (1405, 1, 1))
        self.assertEqual(sales_report.jalali(date(2025, 3, 20)), (1403, 12, 30))
        self.assertEqual(sales_report.jalali(date(2026, 12, 14)), (1405, 9, 23))

    def test_report_and_excel(self):
        base = {"tg_id": 920100, "service": "v2ray", "plan_key": "gone", "base_price_toman": 100_000,
                "payment_kind": "gateway"}
        storage.record_transaction({**base, "order_id": "r1", "action": "buy", "gateway_toman": 80_000,
                                    "coupon_code": "OFF20", "coupon_discount_toman": 20_000})
        storage.record_transaction({**base, "order_id": "r2", "action": "renew", "payment_kind": "wallet",
                                    "wallet_used_toman": 100_000})
        storage.record_transaction({**base, "order_id": "r3", "action": "buy", "payment_kind": "owner"})
        report = sales_report.build("", "9999", timezone.utc)
        total = report["total"]
        self.assertEqual((total["count"], total["cash"], total["wallet"], total["discount"]),
                         (2, 80_000, 100_000, 20_000))
        self.assertEqual(report["owner_count"], 1)
        self.assertEqual(report["codes"]["OFF20"]["count"], 1)
        self.assertIn("OFF20", sales_report.summary_text(report, "x"))
        report["rows"][0]["code"] = "=1+1"
        book = load_workbook(io.BytesIO(sales_report.to_xlsx(report, "x")))
        self.assertEqual(book.sheetnames, ["خلاصه", "بسته‌ها", "کد تخفیف", "روزانه", "تراکنش‌ها"])
        self.assertEqual(book["تراکنش‌ها"]["J2"].data_type, "s")

    def test_month_period_starts_on_first_of_persian_month(self):
        start, _end = sales_report.period_bounds("month", datetime(2026, 12, 14, 9, tzinfo=timezone.utc))
        self.assertTrue(start.startswith("2026-11-22"))


class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_qr_photo_and_buttons(self):
        link = "vless://" + "a" * 300 + "#DE"
        storage.upsert_account(920200, "v2ray", "qr-user", sub_url="https://example.com/sub/abc", links=[link])
        message = SimpleNamespace(reply_photo=AsyncMock(), reply_text=AsyncMock())
        for which in ("s", "0"):
            await bot.send_v2ray_qr(message, 920200, bot.account_ref("qr-user"), which)
            sent = message.reply_photo.await_args.kwargs
            self.assertTrue(sent["photo"].getvalue().startswith(b"\x89PNG"))
            self.assertLessEqual(len(sent["caption"]), 1024)
        keyboard = bot.v2ray_delivery_keyboard("qr-user", "https://example.com/sub/abc")
        self.assertEqual(keyboard.inline_keyboard[0][0].copy_text.text, "https://example.com/sub/abc")
        # The QR button encodes the connection link (first config), never the subscription URL.
        self.assertTrue(keyboard.inline_keyboard[1][0].callback_data.endswith("|0"))
        with patch.object(bot, "qr_png", return_value=b"\x89PNG") as make:
            await bot.send_v2ray_qr(message, 920200, bot.account_ref("qr-user"), "s")
        make.assert_called_once_with(link)

    async def test_redeem_and_admin_creation_messages(self):
        admin = SimpleNamespace(reply_text=AsyncMock())
        context = SimpleNamespace(user_data={})
        awaiting = {"kind": "gift_new", "mode": "card", "step": "amount", "data": {}}
        for value in ("۵۰۰۰۰", "3", "0"):
            await bot.gift_new_step(admin, context, 910001, awaiting, value)
            awaiting = context.user_data.get("awaiting")
        text = admin.reply_text.await_args.args[0]
        code = text.split("<code>")[1].split("</code>")[0]
        user = SimpleNamespace(reply_text=AsyncMock())
        with patch.object(bot, "wallet_enabled", lambda: True):
            await bot.redeem_gift_message(user, context, 920300, code)
        self.assertEqual(storage.wallet_balance(920300), 50_000)


if __name__ == "__main__":
    unittest.main()
