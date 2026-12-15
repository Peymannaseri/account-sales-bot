import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:AUTO_RENEW_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-renew-"))

import bot
import renewal
import storage

GIB = 1024 ** 3
DAY = 86_400
PLAN = {"gb": 10, "days": 30, "months": 1, "price_toman": 100_000, "openvpn_profile": "p10", "title": ""}


class RenewalDecisionTests(unittest.TestCase):
    def test_usage_threshold(self):
        status = {"total_bytes": 10 * GIB, "remaining_bytes": GIB}
        self.assertTrue(renewal.v2ray_usage_reached(status))
        self.assertFalse(renewal.v2ray_usage_reached({**status, "remaining_bytes": 2 * GIB}))
        self.assertFalse(renewal.v2ray_usage_reached({**status, "remaining_bytes": 0}))
        self.assertFalse(renewal.v2ray_usage_reached({"total_bytes": 0, "remaining_bytes": 0}))

    def test_notice_then_renew(self):
        now, sig = 1_000_000.0, "s"
        expiry = now + 2 * DAY
        self.assertEqual(renewal.decide("v2ray", expiry, now, {}, sig), "notice")
        state = {"notice_cycle": str(int(expiry)), "notice_signature": sig, "notice_at": now}
        self.assertEqual(renewal.decide("v2ray", expiry, now + 3600, state, sig), "none")
        self.assertEqual(renewal.decide("v2ray", expiry, now + DAY + 60, state, sig), "renew")
        # OpenVPN replaces the profile, so it waits for the real end.
        self.assertEqual(renewal.decide("openvpn", expiry, now + DAY + 60, state, sig), "none")
        self.assertEqual(renewal.decide("openvpn", expiry, expiry + 60, state, sig), "renew")
        self.assertEqual(renewal.decide("openvpn", expiry, expiry + 4 * DAY, state, sig), "none")
        self.assertEqual(renewal.decide("v2ray", expiry, expiry, state, "new-price"), "notice")

    def test_waiting_profile_is_never_due(self):
        self.assertIsNone(renewal.openvpn_expiry({"found": True}, 0, last_seen=5))


class AutoRenewFlowTests(unittest.IsolatedAsyncioTestCase):
    TG = 910777
    NAME = "auto-renew-user"

    def setUp(self):
        storage.upsert_account(self.TG, "v2ray", self.NAME, plan_key="T10", is_test=False)
        storage.update_auto_renewal(self.TG, "v2ray", self.NAME, enabled=True)
        self.app = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        self.now = time.time()
        self.expiry = self.now + DAY / 2
        for target, value in {
            "plans_for": lambda service: {"T10": PLAN},
            "plan_snapshot": lambda key, service="openvpn": {**PLAN, "plan_key": key},
            "service_sales_enabled": lambda service: True,
            "wallet_enabled": lambda: True,
            "notify_admins": AsyncMock(),
            "_send_post_purchase_message": AsyncMock(),
        }.items():
            patcher = patch.object(bot, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        status = patch.object(bot, "_auto_renew_status", AsyncMock(return_value=self.expiry))
        status.start()
        self.addCleanup(status.stop)

    def tearDown(self):
        with storage._tx(immediate=True) as conn:
            for table in ("pending_payments", "wallet_transactions", "wallets", "fulfillments", "users"):
                conn.execute(f"DELETE FROM {table} WHERE tg_id=?", (self.TG,))

    async def run_once(self, at):
        account = next(a for a in storage.list_auto_renewal_accounts() if a["tg_id"] == self.TG)
        return await bot._auto_renew_one(self.app, account, now=at)

    def fund(self, amount):
        storage.admin_adjust_wallet(
            self.TG, amount, admin_tg_id=910001, operation_id=f"t-{time.time_ns()}"
        )

    async def test_charges_once_after_notice(self):
        self.fund(150_000)
        fulfil = AsyncMock(return_value=("ok", None))
        with patch.object(bot, "fulfill", fulfil), \
             patch.object(bot, "finalize_successful_order", AsyncMock(return_value={})), \
             patch.object(bot, "mark_fulfillment_completed", lambda order_id: True):
            self.assertEqual(await self.run_once(self.now), "notice")
            self.assertEqual(await self.run_once(self.now + 60), "not_due")
            later = self.now + renewal.MIN_NOTICE_SECONDS
            self.assertEqual(await self.run_once(later), "renewed")
            self.assertEqual(await self.run_once(later + 60), "not_due")
        fulfil.assert_awaited_once()
        self.assertEqual(storage.wallet_balance(self.TG), 50_000)

    async def test_cancel_and_low_balance_never_charge(self):
        self.fund(10_000)
        await self.run_once(self.now)
        later = self.now + renewal.MIN_NOTICE_SECONDS
        self.assertEqual(await self.run_once(later), "insufficient")
        storage.update_auto_renewal(self.TG, "v2ray", self.NAME, enabled=False)
        self.assertEqual(storage.list_auto_renewal_accounts(), [])
        self.assertEqual(storage.wallet_balance(self.TG), 10_000)

    async def test_server_failure_refunds_and_stops_after_three_attempts(self):
        self.fund(100_000)
        await self.run_once(self.now)
        later = self.now + renewal.MIN_NOTICE_SECONDS
        with patch.object(bot, "fulfill", AsyncMock(side_effect=RuntimeError("panel down"))):
            results = [await self.run_once(later + i) for i in range(4)]
        self.assertEqual(results, ["retry_later", "retry_later", "failed", "not_due"])
        self.assertEqual(storage.wallet_balance(self.TG), 100_000)
        self.assertEqual(storage.list_pending_for_user(self.TG), [])

    async def test_ninety_percent_warning_has_renew_buttons_and_is_sent_once(self):
        account = next(a for a in storage.list_accounts_for_expiry_monitor() if a["tg_id"] == self.TG)
        status = {"enabled": True, "total_bytes": 100 * GIB, "remaining_bytes": 9 * GIB,
                  "expiry_ms": int((self.now + 20 * DAY) * 1000), "remaining_days_float": 20}
        with patch.object(bot, "run_blocking_retry", AsyncMock(return_value=status)):
            self.assertEqual(await bot._scan_one_account_for_expiry(self.app, account), "usage90")
            self.assertEqual(
                await bot._scan_one_account_for_expiry(self.app, account), "duplicate_or_stale"
            )
        sent = self.app.bot.send_message.await_args.kwargs
        self.assertIn("۹۰٪", sent["text"])
        data = [row[0].callback_data for row in sent["reply_markup"].inline_keyboard]
        self.assertEqual([d.split("|")[0] for d in data], ["rnw", "arn", "myactref"])
        self.assertTrue(all(len(d.encode()) <= 64 for d in data))

    async def test_one_click_button_cannot_buy_twice(self):
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=self.TG), message=SimpleNamespace(reply_text=AsyncMock())
        )
        context = SimpleNamespace(user_data={})
        ref = bot.account_ref(self.NAME)
        with patch.object(bot, "start_order_message", AsyncMock()) as order:
            await bot.one_click_renew(query, context, "v2ray", ref, "1000")
            storage.note_account_renewed(self.TG, "v2ray", self.NAME, 2000)
            await bot.one_click_renew(query, context, "v2ray", ref, "1000")
        order.assert_awaited_once()

    async def test_one_click_keeps_session_coupon(self):
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=self.TG), message=SimpleNamespace(reply_text=AsyncMock())
        )
        context = SimpleNamespace(user_data={"coupon": {"code": "KEEP10", "ts": time.time()}})
        with patch.object(bot, "start_order_message", AsyncMock()) as order:
            await bot.one_click_renew(query, context, "v2ray", bot.account_ref(self.NAME), "1000")
        order.assert_awaited_once()
        self.assertEqual(context.user_data["coupon"]["code"], "KEEP10")

    def test_manual_renewal_closes_the_period(self):
        storage.update_auto_renewal(self.TG, "v2ray", self.NAME, last_expiry=5, notice_cycle="5")
        storage.note_account_renewed(self.TG, "v2ray", self.NAME, 123)
        state = storage.get_auto_renewal(self.TG, "v2ray", self.NAME)
        self.assertEqual((state["last_expiry"], state["notice_cycle"], state["enabled"]), (0, "", True))


if __name__ == "__main__":
    unittest.main()
