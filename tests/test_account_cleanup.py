import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "123456:ACCOUNT_CLEANUP_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-cleanup-import-"))

import account_cleanup
import bot
import storage


def _old(minutes=60):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


class CleanupHelperTests(unittest.TestCase):
    def test_recent_rows_and_bad_timestamps_are_protected(self):
        now = datetime.now(timezone.utc)
        self.assertTrue(account_cleanup.is_recent(now.isoformat(), now))
        self.assertTrue(account_cleanup.is_recent("garbage", now))
        self.assertFalse(account_cleanup.is_recent(_old(60), now))

    def test_openvpn_match_ignores_case_and_realm(self):
        index = account_cleanup.openvpn_name_index({"Fury123456", "fury777@realm"})
        self.assertTrue(account_cleanup.openvpn_exists("fury123456", index))
        self.assertTrue(account_cleanup.openvpn_exists("fury777", index))
        self.assertFalse(account_cleanup.openvpn_exists("fury000000", index))

    def test_ratio_guard_only_applies_to_larger_sets(self):
        self.assertTrue(account_cleanup.guard_ratio(4, 4))
        self.assertTrue(account_cleanup.guard_ratio(20, 10))
        self.assertFalse(account_cleanup.guard_ratio(20, 11))


class CleanupFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="account-bot-cleanup-")
        patcher = patch.object(storage, "DB_FILE", os.path.join(self.tmp, "t.sqlite3"))
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.initialize_storage()

    def _add(self, tg_id, service, identifier, age_minutes=60):
        storage.upsert_account(tg_id, service, identifier)
        conn = storage._connect()
        try:
            conn.execute("UPDATE accounts SET updated_at=? WHERE identifier=?", (_old(age_minutes), identifier))
        finally:
            conn.close()

    def _identifiers(self):
        return sorted(r["identifier"] for r in storage.list_accounts_for_cleanup())

    async def test_removes_only_accounts_missing_on_openvpn_server(self):
        self._add(1, "openvpn", "alive")
        self._add(1, "openvpn", "gone")
        self._add(2, "openvpn", "fresh-gone", age_minutes=1)
        with patch.object(bot.mikrotik, "list_user_names", return_value={"alive", "other"}):
            result = await bot._run_account_cleanup()
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["recent_skipped"], 1)
        self.assertEqual(self._identifiers(), ["alive", "fresh-gone"])

    async def test_empty_server_answer_removes_nothing(self):
        self._add(1, "openvpn", "alive")
        with patch.object(bot.mikrotik, "list_user_names", return_value=set()):
            result = await bot._run_account_cleanup()
        self.assertEqual(result["removed"], 0)
        self.assertEqual(result["services"]["openvpn"]["status"], "error")
        self.assertEqual(self._identifiers(), ["alive"])

    async def test_dry_run_reports_without_deleting(self):
        self._add(1, "openvpn", "gone")
        self._add(1, "openvpn", "alive")
        with patch.object(bot.mikrotik, "list_user_names", return_value={"alive"}):
            result = await bot._run_account_cleanup(dry_run=True)
        self.assertEqual(result["removed"], 1)
        self.assertEqual(self._identifiers(), ["alive", "gone"])

    async def test_v2ray_outage_keeps_everything(self):
        self._add(1, "v2ray", "a@x")
        class Down:
            def healthcheck(self): raise RuntimeError("panel down")
        with patch.object(bot, "XUIClient", Down):
            result = await bot._run_account_cleanup()
        self.assertEqual(result["services"]["v2ray"]["status"], "error")
        self.assertEqual(self._identifiers(), ["a@x"])

    async def test_v2ray_missing_client_is_removed(self):
        self._add(1, "v2ray", "ok@x")
        self._add(1, "v2ray", "del@x")
        class Panel:
            def healthcheck(self): return {}
            def client_exists(self, email): return email == "ok@x"
        with patch.object(bot, "XUIClient", Panel):
            result = await bot._run_account_cleanup()
        self.assertEqual(result["removed"], 1)
        self.assertEqual(self._identifiers(), ["ok@x"])

    async def test_ratio_guard_blocks_mass_deletion(self):
        for i in range(12):
            self._add(1, "openvpn", f"u{i}")
        with patch.object(bot.mikrotik, "list_user_names", return_value={"u0", "u1"}):
            result = await bot._run_account_cleanup()
        self.assertEqual(result["services"]["openvpn"]["status"], "guard")
        self.assertEqual(len(self._identifiers()), 12)

    def test_row_changed_after_read_is_not_deleted(self):
        self._add(1, "openvpn", "renewed")
        row = storage.list_accounts_for_cleanup()[0]
        storage.upsert_account(1, "openvpn", "renewed", profile="new")
        self.assertEqual(storage.delete_accounts_if_unchanged([row]), 0)
        self.assertEqual(self._identifiers(), ["renewed"])


if __name__ == "__main__":
    unittest.main()
    
