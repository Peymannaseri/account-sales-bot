import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "123456:DISCOUNT_CODES_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-discount-import-"))

import bot
import discount_codes as dc
import storage
import user_admin


class PureHelperTests(unittest.TestCase):
    def test_normalize_code(self):
        self.assertEqual(dc.normalize_code("  nowruz-1 "), "NOWRUZ-1")
        self.assertEqual(dc.normalize_code("۱۲۳abc"), "123ABC")
        self.assertEqual(dc.normalize_code("a"), "")
        self.assertEqual(dc.normalize_code("bad code!"), "")

    def test_compute_discount_rounds_down_and_respects_cap(self):
        self.assertEqual(dc.compute_discount(20, 100_000), 20_000)
        self.assertEqual(dc.compute_discount(33, 1_000), 330)
        self.assertEqual(dc.compute_discount(50, 100_000, max_discount_toman=10_000), 10_000)
        self.assertEqual(dc.compute_discount(100, 5_000), 5_000)
        self.assertEqual(dc.compute_discount(10, 0), 0)

    def test_parse_expiry(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertEqual(dc.parse_expiry("0", now), "")
        self.assertEqual(dc.parse_expiry("7", now), (now + timedelta(days=7)).isoformat())
        self.assertTrue(dc.parse_expiry("2026-12-31", now).startswith("2026-12-31T23:59:59"))
        for bad in ("2026-02-30", "2026-11-01", "abc", "99999"):
            with self.assertRaises(dc.DiscountError):
                dc.parse_expiry(bad, now)

    def test_is_expired_fails_closed_on_garbage(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertFalse(dc.is_expired("", now))
        self.assertTrue(dc.is_expired("garbage", now))
        self.assertTrue(dc.is_expired("2026-11-30T00:00:00+00:00", now))
        self.assertFalse(dc.is_expired("2026-12-02T00:00:00+00:00", now))


class _DbCase:
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="account-bot-discount-")
        patcher = patch.object(storage, "DB_FILE", os.path.join(self.tmp, "t.sqlite3"))
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.initialize_storage()

    def make(self, code="OFF20", **kw):
        args = dict(code=code, percent=20, scope="both")
        args.update(kw)
        return dc.create_code(**args)


class CodeRuleTests(_DbCase, unittest.TestCase):
    def check(self, row, **kw):
        args = dict(tg_id=1, action="buy", service="openvpn", price_toman=100_000)
        args.update(kw)
        return dc.check_code(row, **args)

    def test_create_find_and_duplicate(self):
        row = self.make("off20")
        self.assertEqual(row["code"], "OFF20")
        self.assertEqual(dc.find_code("Off20")["id"], row["id"])
        with self.assertRaises(dc.DiscountError):
            self.make("OFF20")
        with self.assertRaises(dc.DiscountError):
            self.make("x")
        with self.assertRaises(dc.DiscountError):
            self.make("BIG", percent=101)

    def test_scope_buy_renew_both(self):
        buy = self.make("BUYONLY", scope="buy")
        renew = self.make("RENEWONLY", scope="renew")
        both = self.make("BOTH")
        self.assertTrue(self.check(buy, action="buy")["ok"])
        self.assertFalse(self.check(buy, action="renew")["ok"])
        self.assertTrue(self.check(renew, action="renew")["ok"])
        self.assertFalse(self.check(renew, action="buy")["ok"])
        self.assertTrue(self.check(both, action="buy")["ok"])
        self.assertTrue(self.check(both, action="renew")["ok"])

    def test_expiry_inactive_and_service_filter(self):
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        expired = self.make("OLD", expires_at=past)
        self.assertFalse(self.check(expired)["ok"])
        row = self.make("V2ONLY", service="v2ray")
        self.assertFalse(self.check(row, service="openvpn")["ok"])
        self.assertTrue(self.check(row, service="v2ray")["ok"])
        dc.set_active(row["id"], False)
        self.assertFalse(self.check(dc.get_code(row["id"]), service="v2ray")["ok"])

    def test_min_price_and_cap(self):
        row = self.make("MIN", min_price_toman=200_000, max_discount_toman=5_000)
        self.assertFalse(self.check(row, price_toman=100_000)["ok"])
        res = self.check(row, price_toman=300_000)
        self.assertTrue(res["ok"])
        self.assertEqual(res["discount_toman"], 5_000)

    def test_usage_limits_and_release(self):
        row = self.make("LIMIT", max_uses=2, per_user_limit=1)
        self.assertTrue(dc.redeem("o1", code_id=row["id"], tg_id=1, discount_toman=100, action="buy"))
        self.assertFalse(dc.redeem("o1", code_id=row["id"], tg_id=1, discount_toman=100, action="buy"))
        fresh = dc.get_code(row["id"])
        self.assertEqual(fresh["used_count"], 1)
        self.assertFalse(self.check(fresh, tg_id=1)["ok"])  # per-user limit
        self.assertTrue(self.check(fresh, tg_id=2)["ok"])
        dc.redeem("o2", code_id=row["id"], tg_id=2, discount_toman=100, action="renew")
        self.assertFalse(self.check(dc.get_code(row["id"]), tg_id=3)["ok"])  # exhausted
        self.assertTrue(dc.release("o2"))
        self.assertFalse(dc.release("o2"))
        self.assertTrue(self.check(dc.get_code(row["id"]), tg_id=3)["ok"])
        self.assertEqual(dc.usage_summary(row["id"])["uses"], 1)

    def test_has_usable_code(self):
        self.assertFalse(dc.has_usable_code("buy"))
        row = self.make("ONLYRENEW", scope="renew")
        self.assertFalse(dc.has_usable_code("buy"))
        self.assertTrue(dc.has_usable_code("renew"))
        dc.set_active(row["id"], False)
        self.assertFalse(dc.has_usable_code("renew"))

    def test_edit_and_delete(self):
        row = self.make("EDIT")
        self.assertTrue(dc.update_number(row["id"], "percent", 35))
        self.assertTrue(dc.update_choice(row["id"], "scope", "renew"))
        self.assertTrue(dc.update_expiry(row["id"], ""))
        got = dc.get_code(row["id"])
        self.assertEqual((got["percent"], got["scope"]), (35, "renew"))
        with self.assertRaises(dc.DiscountError):
            dc.update_number(row["id"], "percent", 0)
        self.assertTrue(dc.delete_code(row["id"]))
        self.assertIsNone(dc.get_code(row["id"]))

    def test_cancel_order_gives_use_back(self):
        row = self.make("CANCELME")
        storage.record_transaction({
            "action": "buy", "tg_id": 5, "order_id": "ord-x", "service": "openvpn",
            "plan_key": "p", "base_price_toman": 100_000, "coupon_code": "CANCELME",
            "coupon_discount_toman": 20_000, "gateway_toman": 80_000,
        })
        dc.redeem("ord-x", code_id=row["id"], tg_id=5, discount_toman=20_000, action="buy")
        self.assertEqual(dc.get_code(row["id"])["used_count"], 1)
        result = user_admin.cancel_order("ord-x", admin_tg_id=910001)
        self.assertTrue(result["coupon_released"])
        self.assertEqual(dc.get_code(row["id"])["used_count"], 0)


class OrderFlowTests(_DbCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _DbCase.setUp(self)
        patcher = patch.object(bot, "plans_for", return_value={"p": {"price_toman": 100_000}})
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_breakdown_applies_coupon_before_wallet(self):
        self.make("TAKE20")
        with patch.object(bot, "referral_enabled", return_value=False), \
                patch.object(bot, "wallet_enabled", return_value=False):
            b = await bot.order_price_breakdown(1, "p", coupon_code="TAKE20", action="buy")
        self.assertEqual(b["coupon_discount_toman"], 20_000)
        self.assertEqual(b["gateway_toman"], 80_000)
        self.assertEqual(b["coupon_code"], "TAKE20")

    async def test_breakdown_rejects_wrong_scope(self):
        self.make("RENEWONLY", scope="renew")
        with patch.object(bot, "referral_enabled", return_value=False), \
                patch.object(bot, "wallet_enabled", return_value=False):
            with self.assertRaises(dc.DiscountError):
                await bot.order_price_breakdown(1, "p", coupon_code="RENEWONLY", action="buy")

    async def test_full_discount_needs_no_gateway(self):
        self.make("FREE", percent=100)
        with patch.object(bot, "referral_enabled", return_value=False), \
                patch.object(bot, "wallet_enabled", return_value=False):
            b = await bot.order_price_breakdown(1, "p", coupon_code="FREE", action="buy")
        self.assertEqual(b["gateway_toman"], 0)

    async def test_finalize_redeems_once_and_records_transaction(self):
        row = self.make("PAID")
        payload = {
            "tg_id": 7, "service": "openvpn", "action": "renew", "plan_key": "p",
            "order_id": "ord-7-a", "base_price_toman": 100_000, "gateway_toman": 80_000,
            "coupon_code": "PAID", "coupon_id": row["id"], "coupon_discount_toman": 20_000,
            "payment_kind": "gateway",
        }
        await bot.finalize_successful_order(dict(payload))
        await bot.finalize_successful_order(dict(payload))
        self.assertEqual(dc.get_code(row["id"])["used_count"], 1)
        rows, _ = storage.list_user_transactions(7)
        self.assertEqual(rows[0]["coupon_code"], "PAID")
        self.assertEqual(rows[0]["coupon_discount_toman"], 20_000)

    def test_wallet_authorization_counts_coupon(self):
        base = {
            "payment_kind": "wallet", "base_price_toman": 100_000, "wallet_used_toman": 60_000,
            "gateway_toman": 0, "amount_rial": 0, "plan_key": "p", "service": "openvpn",
            "plan_snapshot": {"gb": 10, "days": 30, "price_toman": 100_000},
        }
        with self.assertRaises(RuntimeError):
            bot._assert_delivery_payment_authorized(dict(base))
        ok = dict(base, coupon_code="X", coupon_discount_toman=40_000)
        bot._assert_delivery_payment_authorized(ok)  # fully covered: no error

    def test_summary_text_shows_coupon_line(self):
        text = bot.order_summary_text("p", {
            "base_price_toman": 100_000, "referral_discount_toman": 0,
            "coupon_code": "TAKE20", "coupon_discount_toman": 20_000,
            "wallet_used_toman": 0, "gateway_toman": 80_000,
        }, plan_override={"gb": 10, "days": 30, "price_toman": 100_000})
        self.assertIn("TAKE20", text)
        self.assertIn("20,000", text)


if __name__ == "__main__":
    unittest.main()
