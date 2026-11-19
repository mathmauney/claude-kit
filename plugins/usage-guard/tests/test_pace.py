import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "pace.py")
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import pace  # noqa: E402

NOW = 1800000000.0
H = 3600.0


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def win(label, used, left_s, now=NOW):
    return {"label": label, "percentUsed": used, "resetsAt": iso(now + left_s)}


def plan(*windows, credits=False):
    return {"status": "ok", "windows": list(windows), "extraUsage": {"enabled": credits, "currency": "USD"}}


def reading(label, used, age_s, left_s_at_now):
    return {"t": NOW - age_s, "label": label, "reset": NOW + left_s_at_now, "used": used}


class Evaluate(unittest.TestCase):
    def test_five_minutes_left_at_90_is_go(self):
        r = pace.evaluate(plan(win("5-hour limit", 90, 300)), [], NOW)
        self.assertEqual(r["verdict"], "go")
        self.assertAlmostEqual(r["max_projected"], 91.5, delta=0.1)

    def test_99_5_percent_stops_even_with_reset_close(self):
        r = pace.evaluate(plan(win("5-hour limit", 99.5, 300)), [], NOW)
        self.assertEqual(r["verdict"], "stop")

    def test_weekly_80_with_12h_left_is_go(self):
        r = pace.evaluate(plan(win("Weekly · all models", 80, 12 * H)), [], NOW)
        self.assertEqual(r["verdict"], "go")
        self.assertAlmostEqual(r["max_projected"], 86.15, delta=0.1)

    def test_average_pace_alone_can_be_go(self):
        r = pace.evaluate(plan(win("5-hour limit", 40, 2 * H)), [], NOW)
        self.assertEqual(r["verdict"], "go")

    def test_fast_recent_rate_overrides_slow_average(self):
        # avg alone: 80 + 17.8%/h * 0.5h = 88.9 -> go; recent 44%/h -> 102 -> wrap-up
        readings = [reading("5-hour limit", 58, 30 * 60, 30 * 60)]
        r = pace.evaluate(plan(win("5-hour limit", 80, 30 * 60)), readings, NOW)
        self.assertEqual(r["verdict"], "wrap-up")
        self.assertIn("5-hour limit", r["reason"])

    def test_below_floor_is_go_even_when_projected_over(self):
        r = pace.evaluate(plan(win("5-hour limit", 30, 3.75 * H)), [], NOW)
        self.assertGreater(r["max_projected"], 100)
        self.assertEqual(r["verdict"], "go")
        self.assertTrue(r["comfortable"])  # far below the floor: no need to re-check every turn

    def test_near_floor_and_fast_is_not_comfortable(self):
        r = pace.evaluate(plan(win("5-hour limit", 75, 2 * H)), [], NOW)
        self.assertEqual(r["verdict"], "go")
        self.assertFalse(r["comfortable"])

    def test_readings_too_fresh_or_from_another_window_are_ignored(self):
        readings = [
            reading("5-hour limit", 39, 5 * 60, 2 * H),        # under 10 min old
            reading("5-hour limit", 0, 30 * 60, 7 * H),        # previous window
            reading("Weekly · all models", 0, 30 * 60, 2 * H),  # other label
        ]
        r = pace.evaluate(plan(win("5-hour limit", 40, 2 * H)), readings, NOW)
        self.assertEqual(r["verdict"], "go")

    def test_worst_window_wins(self):
        r = pace.evaluate(plan(win("Weekly · all models", 10, 3 * 24 * H),
                               win("5-hour limit", 85, 2 * H)), [], NOW)
        self.assertEqual(r["verdict"], "wrap-up")

    def test_unavailable_is_unknown(self):
        r = pace.evaluate({"status": "unavailable"}, [], NOW)
        self.assertEqual(r["verdict"], "unknown")

    def test_stop_with_extra_usage_mentions_credits(self):
        r = pace.evaluate(plan(win("5-hour limit", 99, 2 * H), credits=True), [], NOW)
        self.assertEqual(r["verdict"], "stop")
        self.assertIn("credits", r["reason"])


# Mon-Fri 08:00-19:00, read in UTC so the tests run the same anywhere.
WORK = {"days": [0, 1, 2, 3, 4], "start": 8.0, "end": 19.0, "tz": dt.timezone.utc}


def at(text):
    return dt.datetime.fromisoformat(text).replace(tzinfo=dt.timezone.utc).timestamp()


THU_1PM = at("2026-11-19T13:00")
FRI_7AM = at("2026-11-20T07:00")


def weekly(used, now):
    return win("Weekly · all models", used, FRI_7AM - now, now)


def read_back(label, used, age_s, now):
    return {"t": now - age_s, "label": label, "reset": FRI_7AM, "used": used}


class WorkingHours(unittest.TestCase):
    def test_working_seconds_skip_nights_and_weekends(self):
        self.assertEqual(pace.working_seconds(at("2026-11-20T18:00"), at("2026-11-23T09:00"), WORK), 2 * H)
        self.assertEqual(pace.working_seconds(THU_1PM, FRI_7AM, WORK), 6 * H)

    def test_weekly_projects_over_working_time_only(self):
        # 2%/h lately: over 18 wall hours 121% (wrap-up), over 6 working hours 97%.
        readings = [read_back("Weekly · all models", 84, 30 * 60, THU_1PM)]
        r = pace.evaluate(plan(weekly(85, THU_1PM)), readings, THU_1PM, WORK)
        self.assertEqual(r["verdict"], "go")
        self.assertAlmostEqual(r["max_projected"], 97.0, delta=0.1)
        self.assertIn("6h 0m working", r["reason"])

    def test_without_a_schedule_every_hour_counts(self):
        readings = [read_back("Weekly · all models", 84, 30 * 60, THU_1PM)]
        r = pace.evaluate(plan(weekly(85, THU_1PM)), readings, THU_1PM)
        self.assertEqual(r["verdict"], "wrap-up")

    def test_working_late_counts_the_next_hour(self):
        late = at("2026-11-19T22:00")
        slow = [read_back("Weekly · all models", 84, 30 * 60, late)]
        self.assertEqual(pace.evaluate(plan(weekly(85, late)), slow, late, WORK)["verdict"], "go")
        fast = [read_back("Weekly · all models", 90, 30 * 60, late)]
        r = pace.evaluate(plan(weekly(95, late)), fast, late, WORK)
        self.assertEqual(r["verdict"], "wrap-up")
        self.assertAlmostEqual(r["max_projected"], 105.0, delta=0.1)

    def test_five_hour_window_keeps_wall_time(self):
        late = at("2026-11-19T22:00")
        five = win("5-hour limit", 85, 2 * H, late)
        readings = [{"t": late - 30 * 60, "label": "5-hour limit", "reset": late + 2 * H, "used": 80}]
        self.assertEqual(pace.evaluate(plan(five), readings, late, WORK)["verdict"], "wrap-up")

    def test_schedule_defaults_and_config(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"USAGE_GUARD_HOME": home}
            with mock.patch.dict(os.environ, env):
                sched = pace.load_schedule()
                self.assertEqual((sched["days"], sched["start"], sched["end"]), ([0, 1, 2, 3, 4], 8.0, 17.0))
                with open(os.path.join(home, "config.json"), "w") as f:
                    json.dump({"work_days": ["mon", "tue", "sat"], "work_hours": [9, 17.5]}, f)
                sched = pace.load_schedule()
                self.assertEqual((sched["days"], sched["start"], sched["end"]), ([0, 1, 5], 9.0, 17.5))
                with open(os.path.join(home, "config.json"), "w") as f:
                    json.dump({"work_hours": None}, f)
                self.assertIsNone(pace.load_schedule())


class Remind(unittest.TestCase):
    def test_no_history_reminds(self):
        self.assertIn("get_usage", pace.remind_text({}, NOW, "pace.py"))

    def test_reminder_names_the_running_python(self):
        self.assertIn(sys.executable.replace("\\", "/"), pace.remind_text({}, NOW, "pace.py"))

    def test_quiet_after_recent_comfortable_go(self):
        state = {"last_check": {"t": NOW - 600, "verdict": "go", "comfortable": True}}
        self.assertEqual(pace.remind_text(state, NOW, "pace.py"), "")

    def test_reminds_after_quiet_period(self):
        state = {"last_check": {"t": NOW - 1000, "verdict": "go", "comfortable": True}}
        self.assertNotEqual(pace.remind_text(state, NOW, "pace.py"), "")

    def test_reminds_when_projection_is_close(self):
        state = {"last_check": {"t": NOW - 600, "verdict": "go", "comfortable": False}}
        self.assertNotEqual(pace.remind_text(state, NOW, "pace.py"), "")

    def test_reminds_after_wrap_up(self):
        state = {"last_check": {"t": NOW - 60, "verdict": "wrap-up", "max_projected": 120}}
        self.assertIn("wrap-up", pace.remind_text(state, NOW, "pace.py"))


class Cli(unittest.TestCase):
    def test_check_records_readings_and_last_check(self):
        now = time.time()
        usage = {"plan": plan(win("5-hour limit", 10, 4 * H, now), win("Weekly · all models", 5, 2 * 24 * H, now))}
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, USAGE_GUARD_HOME=home)
            out = subprocess.run([sys.executable, SCRIPT, "check"], input=json.dumps(usage),
                                 stdout=subprocess.PIPE, universal_newlines=True, env=env, check=True).stdout
            self.assertTrue(out.startswith("go:"), out)
            with open(os.path.join(home, "state.json")) as f:
                state = json.load(f)
            self.assertEqual(len(state["readings"]), 2)
            self.assertEqual(state["last_check"]["verdict"], "go")
            quiet = subprocess.run([sys.executable, SCRIPT, "remind"], input="{}",
                                   stdout=subprocess.PIPE, universal_newlines=True, env=env, check=True).stdout
            self.assertEqual(quiet, "")

    def test_check_takes_the_plan_object_alone(self):
        now = time.time()
        alone = dict(plan(win("5-hour limit", 10, 4 * H, now)), plan="Team")
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, USAGE_GUARD_HOME=home)
            out = subprocess.run([sys.executable, SCRIPT, "check"], input=json.dumps(alone),
                                 stdout=subprocess.PIPE, universal_newlines=True, env=env, check=True).stdout
            self.assertTrue(out.startswith("go:"), out)


if __name__ == "__main__":
    unittest.main()
