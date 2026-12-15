import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("BOT_TOKEN", "123456:SEGMENT_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-segments-"))

import storage

NOW = datetime.now(timezone.utc)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def add_order(tg_id: int, order_id: str, days_ago: float, *, cancelled=False):
    with storage._tx(immediate=True) as conn:
        conn.execute(
            """INSERT INTO transactions(order_id,tg_id,service,action,plan_key,base_price_toman,
               referral_discount_toman,wallet_used_toman,gateway_toman,created_at,legacy)
               VALUES(?,?,?,?,?,?,?,?,?,?,0)""",
            (order_id, tg_id, "v2ray", "buy", "P", 100000, 0, 0, 100000, ago(days_ago)),
        )
        if cancelled:
            conn.execute(
                "INSERT INTO cancelled_orders(order_id,cancelled_at) VALUES(?,?)", (order_id, ago(0))
            )


class BroadcastSegmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for tg in range(930001, 930009):
            storage.mark_user_started(tg)
        # 930001 recent buyer, 930002 lapsed buyer, 930003 never bought,
        # 930004 test only, 930005 only a cancelled order, 930006 warned & not renewed,
        # 930007 warned but renewed afterwards, 930008 has wallet money.
        add_order(930001, "seg-1", 3)
        add_order(930002, "seg-2", 60)
        add_order(930005, "seg-5", 2, cancelled=True)
        add_order(930007, "seg-7", 1)
        with storage._tx(immediate=True) as conn:
            conn.execute("UPDATE users SET test_v2ray=1 WHERE tg_id=930004")
            for tg, name in ((930006, "a6"), (930007, "a7")):
                conn.execute(
                    "INSERT INTO accounts(tg_id,service,identifier,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (tg, "v2ray", name, ago(40), ago(40)),
                )
                account_id = conn.execute(
                    "SELECT id FROM accounts WHERE tg_id=? AND identifier=?", (tg, name)
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO account_expiry_notifications(account_id,warning_sent_at,updated_at) VALUES(?,?,?)",
                    (account_id, ago(2), ago(2)),
                )
            conn.execute("INSERT OR REPLACE INTO wallets(tg_id,balance_toman) VALUES(930008,5000)")

    def ids(self, segment):
        return [i for i in storage.list_broadcast_recipient_ids(segment=segment) if 930001 <= i <= 930008]

    def test_segments(self):
        self.assertEqual(self.ids("all"), list(range(930001, 930009)))
        self.assertEqual(self.ids("buyers"), [930001, 930002, 930007])
        self.assertEqual(self.ids("never"), [930003, 930004, 930005, 930006, 930008])
        self.assertEqual(self.ids("test_only"), [930004])
        self.assertEqual(self.ids("lapsed"), [930002])
        self.assertEqual(self.ids("expiring"), [930006])
        self.assertEqual(self.ids("wallet"), [930008])

    def test_counts_match_lists_and_exclusion_applies(self):
        counts = storage.broadcast_segment_counts(exclude_tg_ids=(930001,))
        self.assertEqual(set(counts), set(storage.BROADCAST_SEGMENTS))
        for key in storage.BROADCAST_SEGMENTS:
            self.assertEqual(
                counts[key], len(storage.list_broadcast_recipient_ids(exclude_tg_ids=(930001,), segment=key))
            )
        self.assertNotIn(930001, storage.list_broadcast_recipient_ids(exclude_tg_ids=(930001,), segment="buyers"))

    def test_unknown_segment_is_rejected(self):
        with self.assertRaises(ValueError):
            storage.list_broadcast_recipient_ids(segment="bogus; DROP TABLE users")


if __name__ == "__main__":
    unittest.main()
