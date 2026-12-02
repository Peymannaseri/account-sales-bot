"""Tests for the features added on top of v1.4.0:

unlimited plans, linked plans, custom username/password at purchase, second admin,
accurate OpenVPN volume (current-period usage + real package volume), staggered
daily backups (database / User Manager / 3x-ui).
"""
import asyncio
import http.server
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

TEST_DATA_DIR = tempfile.mkdtemp(prefix="account-bot-v15-tests-")
os.environ["BOT_TOKEN"] = "123456:V15_TEST_TOKEN"
os.environ["DATA_DIR"] = TEST_DATA_DIR
os.environ.setdefault("PLAN_TEST", "10|30|150000|1M-10G")

import app_settings  # noqa: E402
import bot  # noqa: E402
import config  # noqa: E402
import plans  # noqa: E402
import storage  # noqa: E402
from services import mikrotik, xui  # noqa: E402

GIB = 1024 ** 3
ROOT_ADMIN = 900001


class FakeMessage:
    def __init__(self):
        self.edits = []
        self.replies = []
        self.deleted = False

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))

    async def delete(self):
        self.deleted = True


def callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]


class TemporaryDatabase(unittest.TestCase):
    def setUp(self):
        self.original_db = storage.DB_FILE
        self.tempdir = tempfile.TemporaryDirectory(prefix="account-v15-")
        storage.DB_FILE = os.path.join(self.tempdir.name, "vpn.sqlite3")
        storage.initialize_storage()
        storage.initialize_app_settings(dict(app_settings.DEFAULTS))
        app_settings.refresh_runtime_settings(root_admin_id=ROOT_ADMIN)
        storage.initialize_sale_plans([])
        storage.initialize_service_sale_plans()
        bot.refresh_plans(storage.list_service_sale_plans(), service_aware=True)

    def tearDown(self):
        storage.DB_FILE = self.original_db
        app_settings.refresh_runtime_settings(root_admin_id=config.ROOT_ADMIN_ID)
        bot.refresh_plans()
        self.tempdir.cleanup()

    def reload_plans(self):
        bot.refresh_plans(storage.list_service_sale_plans(), service_aware=True)


# --------------------------------------------------------------------- unlimited plans
class UnlimitedPlanTests(TemporaryDatabase):
    def test_unlimited_openvpn_plan_with_user_count(self):
        storage.create_sale_plan(
            service="openvpn", plan_key="U2", gb=1_000_000, months=1, price_toman=399000,
            openvpn_profile="1mahe-namahdod-n2", max_users=2, admin_tg_id=ROOT_ADMIN,
        )
        rows = {(r["service"], r["plan_key"]): r for r in storage.list_service_sale_plans()}
        self.assertEqual(rows[("openvpn", "U2")]["max_users"], 2)
        self.assertNotIn(("v2ray", "U2"), rows)
        plan = plans._row_to_plan(rows[("openvpn", "U2")])
        self.assertEqual(plan["title"], "نامحدود - 2 کاربره - 1 ماهه")
        self.assertEqual(bot._gb_text(plan), "نامحدود - 2 کاربره")
        self.assertEqual(bot._vol_phrase(plan), "نامحدود - 2 کاربره")
        self.assertEqual(bot._gb_text({"gb": 30}, compact=True), "30GB")
        self.assertEqual(bot._vol_phrase({"gb": 30}), "30 گیگ")

    def test_unlimited_plan_is_openvpn_only(self):
        for kwargs in ({"copy_to_v2ray": True}, {"service": "v2ray"}):
            args = dict(service="openvpn", plan_key="U3", gb=1_000_000, months=1,
                        price_toman=1000, openvpn_profile="p", admin_tg_id=ROOT_ADMIN)
            args.update(kwargs)
            with self.assertRaises(ValueError):
                storage.create_sale_plan(**args)
        with self.assertRaises(ValueError):
            storage.create_sale_plan(service="openvpn", plan_key="U4", gb=10, months=1,
                                     price_toman=1000, openvpn_profile="p", max_users=99)

    def test_resellers_cannot_buy_unlimited_plans(self):
        payload = {"tg_id": 700123, "plan_snapshot": {"gb": 1_000_000}}
        with self.assertRaises(ValueError):
            storage.create_reseller_pending("unlimited-1", payload)

    def test_old_database_without_new_columns_is_upgraded_in_place(self):
        # a v1.4.0 database has no linked / max_users columns
        with storage._tx(immediate=True) as conn:
            conn.executescript(
                """CREATE TABLE service_sale_plans_old AS SELECT service,plan_key,gb,months,days,price_toman,
                          openvpn_profile,sort_order,created_at,updated_at FROM service_sale_plans;
                   DROP TABLE service_sale_plans;
                   ALTER TABLE service_sale_plans_old RENAME TO service_sale_plans;"""
            )
            conn.execute(
                "INSERT INTO service_sale_plans VALUES('openvpn','OLD',10,1,30,100,'P',0,'','')"
            )
        rows = storage.list_service_sale_plans()
        self.assertEqual(rows[0]["max_users"], 0)
        self.assertEqual(storage.get_sale_plan("OLD")["max_users"], 0)


# --------------------------------------------------------------- custom credentials
class CustomCredentialsTests(TemporaryDatabase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        storage.create_sale_plan(service="openvpn", plan_key="A1", gb=10, months=1,
                                 price_toman=100000, openvpn_profile="1M-10G",
                                 copy_to_v2ray=True, admin_tg_id=ROOT_ADMIN)
        self.reload_plans()

    async def test_buy_asks_custom_or_random_first_and_renew_does_not(self):
        for service in ("openvpn", "v2ray"):
            message, context = FakeMessage(), SimpleNamespace(user_data={})
            await bot.start_order_message(message, context, 5001, service, "buy", "A1", "", edit=False)
            self.assertEqual(context.user_data["buy_custom"]["state"], "ask")
            markup = message.replies[-1][1]["reply_markup"]
            self.assertEqual(callbacks(markup)[:2], ["bc|custom", "bc|random"])
        message, context = FakeMessage(), SimpleNamespace(user_data={}, bot=MagicMock())
        with patch.object(bot, "_deliver_verified_pending", AsyncMock()):
            await bot.start_order_message(message, context, ROOT_ADMIN, "openvpn", "renew", "A1", "someone", edit=False)
        self.assertNotIn("buy_custom", context.user_data)

    async def test_username_and_password_steps_validate_and_resume_the_order(self):
        context = SimpleNamespace(user_data={})
        context.user_data["buy_custom"] = {
            "key": ["openvpn", "A1"], "state": "typing", "ts": time.time(),
            "args": {"identifier": "", "referral_code": "", "referrer_tg_id": 0, "payment_method": ""},
        }

        def update(text):
            msg = FakeMessage()
            msg.text = text
            return SimpleNamespace(effective_user=SimpleNamespace(id=5001), message=msg,
                                   effective_chat=SimpleNamespace(send_message=AsyncMock()))

        async def step(text, kind):
            awaiting = {"kind": "buy_custom", "step": kind}
            u = update(text)
            await bot._buy_custom_text_step(u, context, awaiting, text)
            return u

        with patch.object(bot.mikrotik, "user_exists", side_effect=lambda n: n == "taken"), \
                patch.object(bot, "start_order_message", AsyncMock()) as resume:
            u = await step("ab", "username")                    # too short
            self.assertIn("نامعتبر", u.message.replies[-1][0])
            u = await step("taken", "username")                  # exists on MikroTik
            self.assertIn("قبلاً", u.message.replies[-1][0])
            self.assertEqual(context.user_data["awaiting"]["step"], "username")
            u = await step("ali_vpn", "username")
            self.assertEqual(context.user_data["awaiting"]["step"], "password")
            u = await step("123", "password")                    # too short; message is deleted
            self.assertTrue(u.message.deleted)
            self.assertEqual(context.user_data["awaiting"]["step"], "password")
            u = await step("S3cret_pw", "password")
            self.assertTrue(u.message.deleted)
        resume.assert_awaited_once()
        self.assertEqual(resume.await_args.args[3:7], ("openvpn", "buy", "A1", ""))
        saved = context.user_data["buy_custom"]
        self.assertEqual((saved["state"], saved["username"], saved["password"]), ("done", "ali_vpn", "S3cret_pw"))

    async def test_v2ray_asks_for_a_name_only(self):
        context = SimpleNamespace(user_data={})
        context.user_data["buy_custom"] = {"key": ["v2ray", "A1"], "state": "typing", "ts": time.time(), "args": {}}
        msg = FakeMessage()
        update = SimpleNamespace(effective_user=SimpleNamespace(id=5001), message=msg, effective_chat=MagicMock())
        fake_xui = SimpleNamespace(get_client_optional=lambda e: {"client": 1} if e == "taken" else None)
        with patch.object(bot, "XUIClient", return_value=fake_xui), \
                patch.object(bot, "start_order_message", AsyncMock()) as resume:
            await bot._buy_custom_text_step(update, context, {"kind": "buy_custom", "step": "username"}, "taken")
            self.assertIn("قبلاً", msg.replies[-1][0])
            await bot._buy_custom_text_step(update, context, {"kind": "buy_custom", "step": "username"}, "my.v2")
        resume.assert_awaited_once()
        self.assertEqual(context.user_data["buy_custom"]["username"], "my.v2")
        self.assertNotIn("password", context.user_data["buy_custom"])

    async def test_choice_reaches_the_order_snapshot_and_is_consumed(self):
        context = SimpleNamespace(user_data={}, bot=MagicMock())
        context.user_data["buy_custom"] = {
            "key": ["openvpn", "A1"], "state": "done", "ts": time.time(),
            "username": "ali_vpn", "password": "S3cret_pw", "args": {},
        }
        captured = []
        with patch.object(bot, "add_pending", side_effect=lambda authority, payload: captured.append(payload)), \
                patch.object(bot, "_deliver_verified_pending", AsyncMock()):
            await bot.start_order_message(FakeMessage(), context, ROOT_ADMIN, "openvpn", "buy", "A1", "", edit=False)
        snap = captured[-1]["plan_snapshot"]
        self.assertEqual((snap["custom_username"], snap["custom_password"]), ("ali_vpn", "S3cret_pw"))
        self.assertNotIn("buy_custom", context.user_data)          # consumed: the next purchase asks again
        delivered = plans.snapshot_for_delivery(captured[-1])
        self.assertEqual((delivered["custom_username"], delivered["custom_password"]), ("ali_vpn", "S3cret_pw"))

    async def test_delivery_uses_the_choice_and_falls_back_when_the_name_was_taken(self):
        with patch.object(bot.mikrotik, "user_exists", side_effect=lambda n: n == "taken"):
            self.assertEqual(await bot._pick_openvpn_credentials("ali", "pw123456"), ("ali", "pw123456", False))
            user, password, taken = await bot._pick_openvpn_credentials("taken", "pw123456")
            self.assertTrue(taken and user != "taken" and password == "pw123456")
            user, password, taken = await bot._pick_openvpn_credentials("", "")
            self.assertFalse(taken)
            self.assertTrue(user and password.isdigit())
        fake_xui = SimpleNamespace(get_client_optional=lambda e: {"client": 1} if e == "taken" else None)
        self.assertEqual(await bot._pick_v2ray_email(fake_xui, "free"), ("free", False))
        email, taken = await bot._pick_v2ray_email(fake_xui, "taken")
        self.assertTrue(taken and email != "taken")


# ------------------------------------------------------------------------ second admin
class SecondAdminTests(TemporaryDatabase, unittest.IsolatedAsyncioTestCase):
    def update(self, uid):
        message = FakeMessage()
        return SimpleNamespace(effective_user=SimpleNamespace(id=uid), message=message), message

    async def test_root_admin_manages_the_second_admin_with_a_command(self):
        self.assertEqual(app_settings.effective_admin_ids(), (ROOT_ADMIN,))
        update, message = self.update(424242)                     # a stranger is ignored
        context = SimpleNamespace(args=["555000111"], bot=MagicMock(send_message=AsyncMock()))
        await bot.second_admin_command(update, context)
        self.assertEqual(message.replies, [])
        self.assertFalse(app_settings.is_admin(555000111))

        update, message = self.update(ROOT_ADMIN)
        await bot.second_admin_command(update, context)
        self.assertEqual(app_settings.effective_admin_ids(), (ROOT_ADMIN, 555000111))
        self.assertTrue(app_settings.is_admin(555000111))
        self.assertEqual(storage.get_second_admin_id(), 555000111)
        context.bot.send_message.assert_awaited_once()

        update, message = self.update(555000111)                  # the second admin cannot remove itself
        context.args = ["off"]
        await bot.second_admin_command(update, context)
        self.assertTrue(app_settings.is_admin(555000111))

        update, message = self.update(ROOT_ADMIN)
        await bot.second_admin_command(update, context)
        self.assertEqual(app_settings.effective_admin_ids(), (ROOT_ADMIN,))
        self.assertEqual(storage.get_second_admin_id(), 0)

    async def test_invalid_ids_root_id_and_resellers_are_rejected(self):
        context = SimpleNamespace(args=[], bot=MagicMock(send_message=AsyncMock()))
        with patch.object(bot, "reseller_record", side_effect=lambda i: {"id": 1} if i == 7777777 else None):
            for arg, expected in (("abc", "آیدی"), (str(ROOT_ADMIN), "مدیر اصلی"), ("7777777", "ریسلر")):
                update, message = self.update(ROOT_ADMIN)
                context.args = [arg]
                await bot.second_admin_command(update, context)
                self.assertIn(expected, message.replies[-1][0], arg)
        self.assertEqual(storage.get_second_admin_id(), 0)

    async def test_both_admins_receive_notifications_and_see_the_panel_page(self):
        storage.set_second_admin_id(555000111, admin_tg_id=ROOT_ADMIN)
        app_settings.refresh_runtime_settings(root_admin_id=ROOT_ADMIN)
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        await bot.notify_admins(context, "hello")
        self.assertEqual({c.args[0] for c in context.bot.send_message.await_args_list}, {ROOT_ADMIN, 555000111})
        text, markup = bot._second_admin_menu(ROOT_ADMIN)
        self.assertIn("555000111", text)
        self.assertIn("admin2|set", callbacks(markup))
        text, markup = bot._second_admin_menu(555000111)           # the second admin only looks
        self.assertNotIn("admin2|set", callbacks(markup))

    def test_settings_commits_do_not_query_the_database_for_the_second_admin(self):
        storage.set_second_admin_id(555000111, admin_tg_id=ROOT_ADMIN)
        app_settings.refresh_runtime_settings(root_admin_id=ROOT_ADMIN)
        with patch.object(storage, "get_second_admin_id", wraps=storage.get_second_admin_id) as spy:
            for _ in range(5):
                app_settings.APP_SETTINGS.replace(app_settings.get_app_settings_state(), root_admin_id=ROOT_ADMIN)
        self.assertEqual(spy.call_count, 0)
        self.assertTrue(app_settings.is_admin(555000111))


# --------------------------------------------------------------- OpenVPN volume / usage
class FakeResource:
    def __init__(self, rows=None, monitor=None, raises=None):
        self.rows, self.monitor, self.raises = rows or [], monitor, raises

    def get(self, **flt):
        if self.raises:
            raise self.raises
        return [dict(r) for r in self.rows if all(str(r.get(k)) == str(v) for k, v in flt.items())]

    def call(self, command, args):
        return [self.monitor]


class FakeApi:
    def __init__(self, resources):
        self.resources = resources

    def get_resource(self, path):
        return self.resources[path]


def elmira_api(*, limitations=None, links=None, name_for_users="3mahe-60gig", session_error=None):
    profile = "3mahe-20gig"
    sessions = [
        {"user": "elmira", "started": "2026-09-01 10:00:00", "download": "53.0GiB", "upload": "11.0GiB"},   # earlier package
        {"user": "elmira", "started": "2026-11-26 10:00:00", "download": "0.1GiB", "upload": "0.04GiB"},   # this package
        {"user": "other", "started": "2026-11-27 09:00:00", "download": "99GiB", "upload": "99GiB"},
    ]
    return FakeApi({
        "/user-manager/user": FakeResource(
            rows=[{".id": "*1", "name": "elmira"}],
            monitor={"total-download": "53.9GiB", "total-upload": "11.4GiB", "actual-profile": profile}),
        "/user-manager/user-profile": FakeResource(rows=[{
            "user": "elmira", "profile": profile, "state": "running-active", "end-time": "2027-02-22 15:58:55"}]),
        "/user-manager/profile": FakeResource(rows=[{
            "name": profile, "validity": "12w6d", "starts-when": "first-auth", "name-for-users": name_for_users}]),
        "/user-manager/session": FakeResource(rows=sessions, raises=session_error),
        "/user-manager/profile-limitation": FakeResource(
            rows=links if links is not None else [{"profile": profile, "limitation": "3mahe-60gig"}]),
        "/user-manager/limitation": FakeResource(
            rows=limitations if limitations is not None else [{"name": "3mahe-60gig", "transfer-limit": "64424509440B"}]),
    })


class OpenVpnVolumeTests(unittest.TestCase):
    def setUp(self):
        mikrotik._UM_QUOTA_CACHE.clear()

    def test_usage_counts_only_the_current_package_period(self):
        dl, ul, profile, expiry, state, starts_at = mikrotik._routeros_usage_and_profile(elmira_api(), "elmira")
        self.assertAlmostEqual((dl + ul) / GIB, 0.14, places=3)        # not the 65 GiB lifetime counters
        self.assertEqual((profile, state, starts_at), ("3mahe-20gig", "running-active", 0))

    def test_usage_falls_back_to_lifetime_counters_when_sessions_are_unavailable(self):
        dl, ul, *_ = mikrotik._routeros_usage_and_profile(
            elmira_api(session_error=Exception("no such command")), "elmira")
        self.assertAlmostEqual((dl + ul) / GIB, 65.3, places=1)
        with self.assertRaises(OSError):                                # a dead socket must still propagate
            mikrotik._routeros_usage_and_profile(elmira_api(session_error=OSError("reset")), "elmira")

    def test_real_package_volume_comes_from_the_limitation_then_name_for_users(self):
        mikrotik._routeros_usage_and_profile(elmira_api(), "elmira")
        self.assertEqual(mikrotik.profile_quota_bytes("3mahe-20gig"), 60 * GIB)
        mikrotik._UM_QUOTA_CACHE.clear()
        mikrotik._routeros_usage_and_profile(elmira_api(links=[]), "elmira")            # no limitation
        self.assertEqual(mikrotik.profile_quota_bytes("3mahe-20gig"), 60 * GIB)         # name-for-users
        mikrotik._UM_QUOTA_CACHE.clear()
        mikrotik._routeros_usage_and_profile(
            elmira_api(limitations=[{"name": "3mahe-60gig", "transfer-limit": "0B"}], name_for_users=""), "elmira")
        self.assertIsNone(mikrotik.profile_quota_bytes("3mahe-20gig"))                  # unknown -> profile name
        for raw, expected in (("60G", 60 * GIB), ("60.0GiB", 60 * GIB), (64424509440, 64424509440), ("x", None)):
            self.assertEqual(mikrotik._um_size_bytes(raw), expected)

    def status(self, info, plan_registry=None):
        with patch.object(bot, "plans_for", return_value=plan_registry or {}):
            return bot.render_openvpn_status(info, "elmira", {"plan_key": "P"})

    def info(self, **overrides):
        base = {
            "profile": "3mahe-20gig", "usage_available": True, "matched_name": "elmira",
            "total_download": int(0.1 * GIB), "total_upload": int(0.04 * GIB),
            "um_profile_state": 2, "um_profile_starts_at": 0,
            "expiry": datetime.now(timezone.utc) + timedelta(days=86, hours=3, minutes=30),
        }
        base.update(overrides)
        return base

    def test_status_page_shows_real_volume_usage_bar_and_days_hours(self):
        mikrotik._routeros_usage_and_profile(elmira_api(), "elmira")
        text = self.status(self.info())
        self.assertIn("حجم کل: <b>60.00 GB", text)
        self.assertIn("مصرف‌شده: <b>143 MB", text)
        self.assertIn("حجم باقی‌مانده: <b>59.86 GB", text)
        self.assertIn("░░░░░░░░░░ 0%", text)
        self.assertIn("86 روز و 3 ساعت", text)

    def test_status_page_cases(self):
        mikrotik._routeros_usage_and_profile(elmira_api(), "elmira")
        mikrotik._UM_QUOTA_CACHE["test-1day-30mb"] = (time.time(), 214748360, "limitation")   # sub-GB limits are ignored
        self.assertNotIn("حجم کل", self.status(self.info(profile="test-1day-30mb")))
        text = self.status(self.info(usage_available=False))                                   # never invents numbers
        self.assertIn("مصرف‌شده: <b>نامشخص", text)
        self.assertNotIn("▓", text)
        text = self.status(self.info(um_profile_state=3, expiry=datetime.now(timezone.utc) - timedelta(days=1)))
        self.assertIn("پایان یافته", text)
        text = self.status(self.info(um_profile_state=0), {})
        self.assertIn("(از اولین اتصال)", text)
        unlimited = self.status(self.info(total_download=int(7.5 * GIB), total_upload=0), {"P": {"gb": 1_000_000, "max_users": 2}})
        self.assertIn("حجم کل: <b>نامحدود", unlimited)
        self.assertIn("مصرف‌شده: <b>7.50 GB", unlimited)
        self.assertNotIn("░", unlimited)


# ------------------------------------------------------------------------------ backups
class BackupScheduleTests(unittest.IsolatedAsyncioTestCase):
    def test_extra_backups_follow_the_database_hour_with_fixed_offsets(self):
        tz = ZoneInfo("Asia/Tehran")
        at = lambda h, m, s=0: datetime(2026, 11, 28, h, m, s, tzinfo=tz)
        f = bot._seconds_until_next_backup_offset
        self.assertEqual(f(6, 30, now=at(5, 59, 30)), 1830)          # User Manager at 06:30
        self.assertEqual(f(6, 60, now=at(6, 0, 1)), 3599)            # 3x-ui at 07:00
        self.assertEqual(f(6, 30, now=at(6, 31)), 24 * 3600 - 60)    # already past -> tomorrow
        self.assertEqual(f(6, 30, now=at(6, 30)), 24 * 3600)         # exactly now -> never twice
        self.assertEqual(f(24, 30, now=at(0, 10)), 20 * 60)          # hour 24 == midnight
        self.assertEqual(f(99, 30, now=at(5, 0)), 90 * 60)           # invalid hour -> 06:00 + 30
        for hour in range(25):
            self.assertEqual(len({hour * 60, hour * 60 + 30, hour * 60 + 60}), 3)

    async def test_extra_loop_runs_once_follows_the_switch_and_survives_failures(self):
        calls = []

        async def job(app):
            calls.append(app)

        async def run_for(seconds, **kwargs):
            task = asyncio.create_task(bot._extra_backup_loop("app", asyncio.Event(), offset_minutes=30, label="t", **kwargs))
            await asyncio.sleep(seconds)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            return task

        with patch.object(bot, "_seconds_until_next_backup_offset", return_value=0.02):
            with patch.object(bot, "auto_backup_status", return_value={"enabled": True, "hour": 6}):
                await run_for(0.3, job=job)
                self.assertEqual(calls, ["app"])                 # fired once, then waits (61 s guard)
            calls.clear()
            with patch.object(bot, "auto_backup_status", return_value={"enabled": False, "hour": 6}):
                await run_for(0.2, job=job)
                self.assertEqual(calls, [])
            failing = AsyncMock(side_effect=RuntimeError("boom"))
            real_sleep = asyncio.sleep
            with patch.object(bot, "auto_backup_status", return_value={"enabled": True, "hour": 6}), \
                    patch.object(bot.asyncio, "sleep", new=AsyncMock()):
                task = asyncio.create_task(bot._extra_backup_loop(
                    "app", asyncio.Event(), offset_minutes=30, label="t", job=failing))
                await real_sleep(0.3)
                self.assertFalse(task.done())                    # logged and kept running
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertGreaterEqual(failing.await_count, 1)

    async def test_jobs_send_the_backup_to_every_admin_and_report_failures(self):
        sent, texts = [], []

        class FakeBot:
            async def send_document(self, chat_id, document, caption, parse_mode):
                sent.append((chat_id, document.filename))

            async def send_message(self, chat_id, text):
                texts.append((chat_id, text))

        app = SimpleNamespace(bot=FakeBot())
        storage_ids = (ROOT_ADMIN, 555000111)
        path = os.path.join(tempfile.gettempdir(), "umbackup-20261128-063000.umb")
        with open(path, "wb") as fh:
            fh.write(b"UMB" * 100)
        with patch.object(bot, "effective_admin_ids", return_value=storage_ids), \
                patch.object(bot.mikrotik, "create_and_download_um_backup", return_value=path):
            await bot._send_scheduled_um_backup(app)
        self.assertEqual([c for c, _ in sent], list(storage_ids))
        self.assertFalse(os.path.exists(path))                   # temporary copy removed
        sent.clear()
        class BrokenXui:
            def download_db_backup(self):
                raise RuntimeError("HTTP 401")
        with patch.object(bot, "effective_admin_ids", return_value=storage_ids), \
                patch.object(bot, "XUIClient", BrokenXui):
            await bot._send_scheduled_xui_backup(app)
        self.assertEqual(sent, [])
        self.assertEqual([c for c, _ in texts], list(storage_ids))
        self.assertIn("HTTP 401", texts[0][1])


class UserManagerBackupTests(unittest.TestCase):
    """create_and_download_um_backup against a fake RouterOS (shared folder == container mount)."""

    def setUp(self):
        self.mount = tempfile.mkdtemp(prefix="um-mount-")
        self.env = patch.dict(os.environ, {
            "UM_BACKUP_CONTAINER_DIR": self.mount, "UM_BACKUP_ROUTER_DIR": "bot-patch", "UM_BACKUP_KEEP": "2"})
        self.env.start()
        self.sleep = patch("time.sleep", lambda s: None)
        self.sleep.start()
        self.ids = iter(range(1, 1000))
        self.clock = iter(range(0, 1000))

        class Dt:
            @staticmethod
            def now():
                return datetime(2026, 11, 28, 6, 30, next(test.clock) % 60)

        test = self
        self.dt = patch.object(mikrotik, "datetime", Dt)
        self.dt.start()

    def tearDown(self):
        for p in (self.dt, self.sleep, self.env):
            p.stop()

    def router(self, timeout_on_save=False):
        test = self
        state = SimpleNamespace(files={}, connections=0)

        class Files:
            def get(self):
                return [dict(r) for r in state.files.values()]

            def set(self, id, name):
                state.files[id]["name"] = name
                with open(os.path.join(test.mount, os.path.basename(name)), "wb") as fh:
                    fh.write(b"UMB" * 1000)

            def remove(self, id):
                rec = state.files.pop(id)
                path = os.path.join(test.mount, os.path.basename(rec["name"]))
                if os.path.exists(path):
                    os.remove(path)

        class Db:
            def call(self, command, args):
                rid = "*%d" % next(test.ids)
                state.files[rid] = {"id": rid, "name": args["name"] + ".umb"}      # the router finishes the save
                if timeout_on_save:
                    raise TimeoutError("timed out")

        class Api:
            def get_resource(self, path):
                return Files() if path == "/file" else Db()

        def connect(settings=None):
            state.connections += 1
            return SimpleNamespace(disconnect=lambda: None), Api()

        return state, patch.object(mikrotik, "connect_mikrotik", connect)

    def test_backup_is_copied_and_the_newest_copies_stay_on_the_router(self):
        state, connect = self.router()
        with connect:
            for _ in range(4):
                path = mikrotik.create_and_download_um_backup()
                self.assertEqual(os.path.getsize(path), 3000)
                os.remove(path)
        self.assertEqual(len(state.files), 2)                                   # UM_BACKUP_KEEP=2
        self.assertEqual(sorted(os.listdir(self.mount)), sorted(os.path.basename(r["name"]) for r in state.files.values()))

    def test_a_slow_router_does_not_fail_the_backup(self):
        state, connect = self.router(timeout_on_save=True)
        with connect:
            path = mikrotik.create_and_download_um_backup()
        self.assertEqual(os.path.getsize(path), 3000)
        self.assertEqual(state.connections, 2)                                  # reconnected, then waited for the file
        os.remove(path)

    def test_missing_mount_gives_a_clear_error_when_mount_is_required(self):
        with patch.dict(os.environ, {"UM_BACKUP_CONTAINER_DIR": "/nonexistent-dir", "UM_BACKUP_TRANSPORT": "mount"}):
            with self.assertRaisesRegex(RuntimeError, "mount"):
                mikrotik.create_and_download_um_backup()

    def test_without_a_mounted_folder_the_file_is_downloaded_from_the_router(self):
        """Ubuntu server: no shared folder, so the bot downloads the file with the API credentials."""
        state, connect = self.router()
        calls = []

        def fake_download(host, user, password, remote_name, destination, transport):
            calls.append((host, user, password, remote_name, transport))
            with open(destination, "wb") as fh:
                fh.write(b"UMB" * 1000)

        env = {"UM_BACKUP_CONTAINER_DIR": "/nonexistent-dir", "UM_BACKUP_TRANSPORT": "auto"}
        settings = {"api_ip": "10.0.0.1", "api_user": "admin", "api_pass": "secret"}
        with patch.dict(os.environ, env), connect, \
                patch.object(mikrotik, "settings_snapshot", return_value=settings), \
                patch.object(mikrotik, "_um_download_remote", fake_download):
            for _ in range(4):
                os.remove(mikrotik.create_and_download_um_backup())
        self.assertEqual(len(calls), 4)
        host, user, password, remote_name, transport = calls[0]
        self.assertEqual((host, user, password, transport), ("10.0.0.1", "admin", "secret", "auto"))
        self.assertTrue(remote_name.startswith("umbackup-") and remote_name.endswith(".umb"))
        self.assertNotIn("/", remote_name)                                      # router root, no shared folder
        self.assertEqual(len(state.files), 2)                                    # newest UM_BACKUP_KEEP=2 stay on the router


class RemoteDownloadTests(unittest.TestCase):
    """_um_download_remote: SFTP first, FTP as the fallback (fakes for paramiko / ftplib)."""

    def setUp(self):
        self.dest = os.path.join(tempfile.mkdtemp(prefix="um-dl-"), "x.umb")

    def fake_paramiko(self, connect_error=None):
        test = self

        class Sftp:
            def get(self, remote, destination):
                with open(destination, "wb") as fh:
                    fh.write(b"SFTP:" + remote.encode())

        class Ssh:
            def set_missing_host_key_policy(self, policy):
                pass

            def connect(self, host, **kwargs):
                if connect_error:
                    raise connect_error
                test.connect_kwargs = dict(kwargs, host=host)

            def open_sftp(self):
                return Sftp()

            def close(self):
                test.ssh_closed = True

        return SimpleNamespace(SSHClient=Ssh, AutoAddPolicy=object)

    def fake_ftp(self, error=None):
        class Ftp:
            def connect(self, host, port, timeout=None):
                if error:
                    raise error

            def login(self, user, password):
                pass

            def set_pasv(self, flag):
                pass

            def retrbinary(self, command, callback):
                callback(b"FTP:" + command.encode())

            def close(self):
                pass

        return Ftp

    def read(self):
        with open(self.dest, "rb") as fh:
            return fh.read()

    def test_sftp_is_preferred_and_closed(self):
        with patch.dict("sys.modules", {"paramiko": self.fake_paramiko()}):
            self.assertEqual(mikrotik._um_download_remote("10.0.0.1", "admin", "pw", "um.umb", self.dest), "sftp")
        self.assertEqual(self.read(), b"SFTP:um.umb")
        self.assertTrue(self.ssh_closed)
        self.assertEqual((self.connect_kwargs["username"], self.connect_kwargs["look_for_keys"]), ("admin", False))

    def test_ftp_is_used_when_sftp_fails_or_paramiko_is_missing(self):
        with patch.dict("sys.modules", {"paramiko": self.fake_paramiko(connect_error=OSError("refused"))}), \
                patch("ftplib.FTP", self.fake_ftp()):
            self.assertEqual(mikrotik._um_download_remote("h", "u", "p", "um.umb", self.dest), "ftp")
        self.assertEqual(self.read(), b"FTP:RETR um.umb")
        with patch.dict("sys.modules", {"paramiko": None}), patch("ftplib.FTP", self.fake_ftp()):
            self.assertEqual(mikrotik._um_download_remote("h", "u", "p", "um.umb", self.dest), "ftp")

    def test_forced_transport_and_combined_errors(self):
        with patch.dict("sys.modules", {"paramiko": self.fake_paramiko(connect_error=OSError("refused"))}), \
                patch("ftplib.FTP", self.fake_ftp(error=TimeoutError("timed out"))):
            with self.assertRaises(RuntimeError) as both:
                mikrotik._um_download_remote("h", "u", "p", "um.umb", self.dest)
            self.assertIn("sftp: OSError", str(both.exception))
            self.assertIn("ftp: TimeoutError", str(both.exception))
            with self.assertRaises(RuntimeError) as only_sftp:
                mikrotik._um_download_remote("h", "u", "p", "um.umb", self.dest, "sftp")
            self.assertNotIn("ftp: ", str(only_sftp.exception).replace("sftp: ", ""))
        with patch.dict("sys.modules", {"paramiko": None}):
            with self.assertRaisesRegex(RuntimeError, "paramiko is not installed"):
                mikrotik._um_download_remote("h", "u", "p", "um.umb", self.dest, "sftp")


class XuiBackupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = os.path.join(tempfile.mkdtemp(), "x-ui.db")
        conn = sqlite3.connect(db)
        conn.execute("create table t(a)")
        conn.commit()
        conn.close()
        with open(db, "rb") as fh:
            cls.data = fh.read()
        cls.mode = "ok"
        outer = cls

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer TOKEN":
                    self.send_response(401)
                    self.end_headers()
                    return
                if outer.mode == "ok" and self.path == "/base/panel/api/server/getDb":
                    body = outer.data
                elif outer.mode == "legacy" and self.path == "/base/server/getDb":
                    body = outer.data
                elif outer.mode == "html":
                    body = b"<html>login</html>"
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def client(self, token="TOKEN"):
        return xui.XUIClient({"xui_scheme": "http", "xui_host": "127.0.0.1", "xui_port": self.server.server_address[1],
                              "xui_base_path": "/base", "xui_api_token": token})

    def test_database_is_downloaded_and_validated(self):
        type(self).mode = "ok"
        path = self.client().download_db_backup()
        self.assertTrue(os.path.basename(path).startswith("xui-") and path.endswith(".db"))
        check = sqlite3.connect(path)
        check.execute("select * from t")                                         # a real SQLite file
        check.close()
        os.remove(path)
        type(self).mode = "legacy"
        os.remove(self.client().download_db_backup())                            # older panel path

    def test_html_error_pages_and_bad_tokens_are_rejected(self):
        type(self).mode = "html"
        with self.assertRaisesRegex(xui.XUIError, "SQLite"):
            self.client().download_db_backup()
        type(self).mode = "ok"
        with self.assertRaisesRegex(xui.XUIError, "401") as ctx:
            self.client("WRONG").download_db_backup()
        self.assertNotIn("WRONG", str(ctx.exception))
        with self.assertRaises(xui.XUIError):
            self.client("").download_db_backup()
        leftovers = [f for f in os.listdir(tempfile.gettempdir()) if f.startswith("xui-") and f.endswith(".part")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
