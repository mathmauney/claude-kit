import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import budget  # noqa: E402

NOW = datetime(2026, 10, 15, 15, 30, tzinfo=timezone.utc)


def usage(window=11, weekly=35, weekly_reset_hours=20.0, spent="0.00", status="ok", wrap=True, reset=True):
    weekly_win = {"label": "Weekly · all models", "percentUsed": weekly}
    if reset:
        weekly_win["resetsAt"] = (NOW + timedelta(hours=weekly_reset_hours)).isoformat().replace("+00:00", "Z")
    plan = {
        "status": status,
        "windows": [
            {"label": "5-hour limit", "percentUsed": window, "resetsAt": "2026-10-15T17:00:00.458Z"},
            weekly_win,
            {"label": "Weekly · Fable", "percentUsed": 4, "resetsAt": "2026-10-16T12:00:00.458Z"},
        ],
        "extraUsage": {"enabled": True, "spent": spent, "monthlyLimit": "1000.00", "currency": "USD"},
    }
    return {"plan": plan, "context": {}} if wrap else plan


class WeeklyCeiling(unittest.TestCase):
    def test_flat_before_ramp(self):
        self.assertEqual(budget.weekly_ceiling(100), 80.0)
        self.assertEqual(budget.weekly_ceiling(48), 80.0)

    def test_ramp(self):
        self.assertAlmostEqual(budget.weekly_ceiling(24), 90.0)

    def test_clamped_at_cap(self):
        self.assertEqual(budget.weekly_ceiling(1), 98.0)
        self.assertEqual(budget.weekly_ceiling(0), 98.0)


class Decide(unittest.TestCase):
    def test_plenty_of_room_gives_full_wave(self):
        d = budget.decide(usage(), 0.0, NOW)
        self.assertFalse(d["stop"])
        self.assertEqual(d["wave_size"], 6)

    def test_bare_plan_object_accepted(self):
        d = budget.decide(usage(wrap=False), 0.0, NOW)
        self.assertFalse(d["stop"])

    def test_window_at_limit_stops(self):
        d = budget.decide(usage(window=90), 0.0, NOW)
        self.assertTrue(d["stop"])
        self.assertIn("5-hour", d["reason"])

    def test_small_headroom_stops(self):
        d = budget.decide(usage(window=86), 0.0, NOW)
        self.assertTrue(d["stop"])

    def test_wave_sizes_scale(self):
        self.assertEqual(budget.decide(usage(window=70), 0.0, NOW)["wave_size"], 4)
        self.assertEqual(budget.decide(usage(window=80), 0.0, NOW)["wave_size"], 2)

    def test_weekly_far_from_reset_stops_at_80(self):
        d = budget.decide(usage(window=20, weekly=85, weekly_reset_hours=100), 0.0, NOW)
        self.assertTrue(d["stop"])
        self.assertIn("weekly", d["reason"].lower())

    def test_weekly_near_reset_allows_more(self):
        d = budget.decide(usage(window=50, weekly=85, weekly_reset_hours=10), 0.0, NOW)
        self.assertFalse(d["stop"])
        self.assertEqual(d["wave_size"], 2)

    def test_extra_usage_moving_stops(self):
        d = budget.decide(usage(spent="0.01"), 0.0, NOW)
        self.assertTrue(d["stop"])
        self.assertIn("extra", d["reason"].lower())

    def test_no_start_extra_records_but_does_not_stop(self):
        d = budget.decide(usage(spent="3.50"), None, NOW)
        self.assertFalse(d["stop"])
        self.assertEqual(d["extra_spent"], 3.5)

    def test_unavailable_status_stops(self):
        d = budget.decide(usage(status="unavailable"), 0.0, NOW)
        self.assertTrue(d["stop"])

    def test_missing_weekly_reset_stops(self):
        d = budget.decide(usage(reset=False), 0.0, NOW)
        self.assertTrue(d["stop"])

    def test_past_weekly_reset_treated_as_zero_hours(self):
        d = budget.decide(usage(weekly=90, weekly_reset_hours=-2), 0.0, NOW)
        self.assertEqual(d["hours_to_weekly_reset"], 0.0)
        self.assertEqual(d["weekly_ceiling"], 98.0)

    def test_custom_window_stop(self):
        d = budget.decide(usage(window=31), 0.0, NOW, window_stop=30)
        self.assertTrue(d["stop"])

    def test_window_stop_cannot_be_raised(self):
        d = budget.decide(usage(window=91), 0.0, NOW, window_stop=100)
        self.assertTrue(d["stop"])

    def test_plan_without_extra_usage_runs(self):
        u = usage()
        del u["plan"]["extraUsage"]
        d = budget.decide(u, 0.0, NOW)
        self.assertFalse(d["stop"])
        self.assertEqual(d["extra_spent"], 0.0)

    def test_no_usage_without_cap_stops(self):
        d = budget.decide({"plan": {"status": "not_applicable"}}, None, NOW)
        self.assertTrue(d["stop"])
        self.assertIn("max_agents", d["reason"])

    def test_no_usage_with_cap_counts_launches(self):
        d = budget.decide({"plan": {"status": "absent"}}, None, NOW, launched=0, max_agents=10)
        self.assertEqual((d["stop"], d["wave_size"], d["mode"]), (False, 4, "fixed"))
        d = budget.decide({"plan": {"status": "absent"}}, None, NOW, launched=8, max_agents=10)
        self.assertEqual((d["stop"], d["wave_size"]), (False, 2))
        d = budget.decide({"plan": {"status": "absent"}}, None, NOW, launched=10, max_agents=10)
        self.assertTrue(d["stop"])

    def test_error_status_with_windows_still_fails_closed(self):
        u = usage(status="unavailable")
        d = budget.decide(u, 0.0, NOW, max_agents=10)
        self.assertTrue(d["stop"])
        self.assertNotIn("mode", d)

    def test_missing_spent_fails_closed(self):
        u = usage()
        u["plan"]["extraUsage"]["spent"] = None
        d = budget.decide(u, 0.0, NOW)
        self.assertTrue(d["stop"])
        self.assertIn("unreadable", d["reason"])


if __name__ == "__main__":
    unittest.main()
