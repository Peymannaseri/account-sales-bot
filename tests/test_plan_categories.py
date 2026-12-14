import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "123456:PLAN_CATEGORY_TEST_TOKEN")
os.environ.setdefault("ADMIN_IDS", "910001")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="account-bot-plancat-import-"))

import bot
import plans

U = plans.UNLIMITED_PLAN_GB
PLANS = {
    "a": {"gb": 10, "months": 1, "days": 30, "price_toman": 100, "title": "x"},
    "b": {"gb": 50, "months": 3, "days": 90, "price_toman": 300, "title": "x"},
    "c": {"gb": U, "months": 1, "days": 30, "price_toman": 500, "max_users": 2, "title": "x"},
    "d": {"gb": U, "months": 3, "days": 90, "price_toman": 900, "max_users": 2, "title": "x"},
    "e": {"gb": 20, "months": 1, "days": 30, "price_toman": 150, "title": "x"},
}


class _Button:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text, self.callback_data = text, callback_data


class _Markup:
    def __init__(self, rows):
        self.inline_keyboard = rows


def _cbs(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


class PureTests(unittest.TestCase):
    def test_types_and_durations(self):
        self.assertEqual(plans.plan_types(PLANS), ["u", "v"])
        self.assertEqual(plans.plan_durations(PLANS, "v"), ["m1", "m3"])
        self.assertEqual(plans.duration_label("m3"), "3 ماهه")
        self.assertEqual(plans.duration_label("d45"), "45 روزه")
        self.assertEqual(plans.filter_plans(PLANS, "v", "m1"), ["a", "e"])
        self.assertEqual(plans.filter_plans(PLANS, "u", "m3"), ["d"])

    def test_plans_are_listed_smallest_volume_first_then_cheapest(self):
        shuffled = {
            "p90": {"gb": 90, "months": 3, "days": 90, "price_toman": 1_900_000},
            "p30": {"gb": 30, "months": 3, "days": 90, "price_toman": 700_000},
            "p60": {"gb": 60, "months": 3, "days": 90, "price_toman": 1_200_000},
            "u5": {"gb": U, "months": 3, "days": 90, "price_toman": 3_000_000, "max_users": 5},
            "u2": {"gb": U, "months": 3, "days": 90, "price_toman": 2_000_000, "max_users": 2},
        }
        self.assertEqual(plans.filter_plans(shuffled, "v", "m3"), ["p30", "p60", "p90"])
        self.assertEqual(plans.filter_plans(shuffled, "u", "m3"), ["u2", "u5"])

    def test_day_only_plans_sort_by_length(self):
        mixed = {"x": {"gb": 5, "months": 0, "days": 45}, "y": {"gb": 5, "months": 1, "days": 30}}
        self.assertEqual(plans.plan_durations(mixed), ["m1", "d45"])


class KeyboardTests(unittest.TestCase):
    def kb(self, registry, **kw):
        with patch.object(bot, "plans_for", return_value=registry), \
                patch.object(bot, "InlineKeyboardButton", _Button), \
                patch.object(bot, "InlineKeyboardMarkup", _Markup):
            return _cbs(bot.plans_keyboard("buy", "openvpn", **kw))

    def test_top_level_shows_type_categories(self):
        cbs = self.kb(PLANS)
        self.assertEqual([c for _, c in cbs[:2]], ["pcat|buy|openvpn|u|-|s", "pcat|buy|openvpn|v|-|s"])
        self.assertEqual(cbs[-1][1], "svc|openvpn")

    def test_type_then_duration_then_plans(self):
        duration_level = self.kb(PLANS, ptype="v")
        self.assertEqual([c for _, c in duration_level[:2]],
                         ["pcat|buy|openvpn|v|m1|s", "pcat|buy|openvpn|v|m3|s"])
        self.assertEqual([t for t, _ in duration_level[:2]], ["1 ماهه", "3 ماهه"])
        self.assertEqual(duration_level[-1][1], "pcat|buy|openvpn|-|-|s")
        plan_level = self.kb(PLANS, ptype="v", duration="m1")
        self.assertEqual([c for _, c in plan_level[:2]], ["plan|buy|openvpn|a", "plan|buy|openvpn|e"])
        self.assertEqual(plan_level[-1][1], "pcat|buy|openvpn|v|-|s")

    def test_single_choice_steps_are_skipped(self):
        only_volume_one_month = {k: PLANS[k] for k in ("a", "e")}
        cbs = self.kb(only_volume_one_month)
        self.assertEqual([c for _, c in cbs[:2]], ["plan|buy|openvpn|a", "plan|buy|openvpn|e"])
        self.assertEqual(cbs[-1][1], "svc|openvpn")
        only_volume_two_durations = {k: PLANS[k] for k in ("a", "b")}
        cbs = self.kb(only_volume_two_durations)
        self.assertEqual([c for _, c in cbs[:2]], ["pcat|buy|openvpn|v|m1|s", "pcat|buy|openvpn|v|m3|s"])
        self.assertEqual(cbs[-1][1], "svc|openvpn")

    def test_back_code_for_account_renewal(self):
        cbs = self.kb(PLANS, back_callback="myacct|openvpn|user1")
        self.assertTrue(cbs[0][1].endswith("|a"))
        self.assertEqual(cbs[-1][1], "myacct|openvpn|user1")
        cbs = self.kb(PLANS, back_callback="myacctref|openvpn|abc")
        self.assertTrue(cbs[0][1].endswith("|r"))

    def test_callback_data_fits_telegram_limit(self):
        for _, cb in self.kb(PLANS, ptype="v") + self.kb(PLANS, ptype="u", duration="m3"):
            self.assertLessEqual(len(cb.encode()), 64)

    def test_volume_note_only_when_volume_plans_exist(self):
        with patch.object(bot, "plans_for", return_value=PLANS):
            self.assertIn("محدودیتی برای تعداد کاربر", bot.plans_prompt("openvpn"))
            self.assertIn("محدودیتی برای تعداد کاربر", bot.plans_prompt("openvpn", ptype="v"))
            self.assertNotIn("محدودیتی برای تعداد کاربر", bot.plans_prompt("openvpn", ptype="u"))
        unlimited_only = {k: PLANS[k] for k in ("c", "d")}
        with patch.object(bot, "plans_for", return_value=unlimited_only):
            self.assertNotIn("محدودیتی برای تعداد کاربر", bot.plans_prompt("openvpn"))


if __name__ == "__main__":
    unittest.main()
