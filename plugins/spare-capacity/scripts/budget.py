#!/usr/bin/env python3
"""Budget guard for the spare-capacity skills: decide from plan usage whether to launch more agents.

With plan usage readable (the desktop app's get_usage tool), it keeps the 5-hour window under
--window-stop, keeps the weekly all-models window under a ceiling that rises as its reset nears,
and stops as soon as extra-usage spend moves. Without plan usage (a terminal session, an API key),
it stops, unless the config sets without_usage.max_agents: then it allows that many agent launches
per run in total, counted by the caller and passed as --launched.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Optional

import config

WINDOW_STOP = 90.0
WEEKLY_FLOOR = 80.0
WEEKLY_RAMP = 20.0
WEEKLY_CAP = 98.0
WEEKLY_RAMP_HOURS = 48.0
WAVE_SIZES = [(30.0, 6), (15.0, 4), (5.0, 2)]
FIXED_WAVE = 4
NO_USAGE = ("absent", "not_applicable", "unavailable")


def weekly_ceiling(hours_to_reset):
    raw = WEEKLY_FLOOR + WEEKLY_RAMP * (1 - hours_to_reset / WEEKLY_RAMP_HOURS)
    return max(WEEKLY_FLOOR, min(WEEKLY_CAP, raw))


def _parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _find_window(plan, predicate):
    for w in plan.get("windows") or []:
        if predicate((w.get("label") or "").lower()):
            return w
    return None


def _fixed(plan, launched, max_agents):
    out = {"stop": True, "reason": "", "wave_size": 0, "extra_spent": 0.0, "mode": "fixed",
           "launched": launched, "max_agents": max_agents}
    if max_agents <= 0:
        out["reason"] = ("plan usage is %r and without_usage.max_agents is not set, so there is no budget to spend"
                         % plan.get("status"))
        return out
    left = max_agents - launched
    if left <= 0:
        out["reason"] = "launched %d of %d agents allowed without plan usage" % (launched, max_agents)
        return out
    out.update(stop=False, wave_size=min(FIXED_WAVE, left), reason="%d of %d agents left" % (left, max_agents))
    return out


def decide(usage, start_extra, now, window_stop=WINDOW_STOP, launched=0, max_agents=0):
    plan = usage["plan"] if "plan" in usage else usage
    if plan.get("status") in NO_USAGE and not plan.get("windows"):
        return _fixed(plan, launched, max_agents)
    window_stop = min(window_stop, WINDOW_STOP)
    extra = plan.get("extraUsage") or {}
    raw_spent = extra.get("spent")
    spent = float(raw_spent) if raw_spent not in (None, "") else 0.0
    out = {"stop": True, "reason": "", "wave_size": 0, "extra_spent": spent}
    if extra.get("enabled") and raw_spent in (None, ""):
        out["reason"] = "extra usage spend unreadable"
        return out

    if plan.get("status") != "ok":
        out["reason"] = "plan usage status is %r" % plan.get("status")
        return out

    five = _find_window(plan, lambda l: l.startswith("5-hour"))
    weekly = _find_window(plan, lambda l: l.startswith("weekly") and "all models" in l)
    if five is None or weekly is None or not weekly.get("resetsAt"):
        out["reason"] = "could not find the 5-hour window or weekly all-models reset in plan usage"
        return out

    hours = max(0.0, (_parse_time(weekly["resetsAt"]) - now).total_seconds() / 3600)
    ceiling = weekly_ceiling(hours)
    window_pct = float(five["percentUsed"])
    weekly_pct = float(weekly["percentUsed"])
    out.update(
        window_pct=window_pct,
        weekly_pct=weekly_pct,
        weekly_ceiling=round(ceiling, 1),
        hours_to_weekly_reset=round(hours, 1),
    )

    if start_extra is not None and spent > start_extra:
        out["reason"] = "extra usage moved from %.2f to %.2f" % (start_extra, spent)
        return out
    if window_pct >= window_stop:
        out["reason"] = "5-hour window at %.0f%% (stop at %.0f%%)" % (window_pct, window_stop)
        return out
    if weekly_pct >= ceiling:
        out["reason"] = "weekly all-models at %.0f%% (ceiling %.1f%%, %.1fh to reset)" % (weekly_pct, ceiling, hours)
        return out

    headroom = min(window_stop - window_pct, ceiling - weekly_pct)
    out["headroom"] = round(headroom, 1)
    for threshold, size in WAVE_SIZES:
        if headroom >= threshold:
            out.update(stop=False, wave_size=size, reason="headroom %.1f points" % headroom)
            return out
    out["reason"] = "headroom %.1f points is below the minimum wave" % headroom
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start-extra", type=float, default=None)
    p.add_argument("--window-stop", type=float, default=WINDOW_STOP)
    p.add_argument("--now", default=None, help="ISO timestamp; defaults to current UTC time")
    p.add_argument("--launched", type=int, default=0, help="agents launched so far this run")
    p.add_argument("--max-agents", type=int, default=None,
                   help="agent cap without plan usage; defaults to the config's without_usage.max_agents")
    args = p.parse_args()
    now = _parse_time(args.now) if args.now else datetime.now(timezone.utc)
    max_agents = args.max_agents
    if max_agents is None:
        try:
            max_agents = config.load()["without_usage"]["max_agents"]
        except config.ConfigError:
            max_agents = 0
    print(json.dumps(decide(json.load(sys.stdin), args.start_extra, now, args.window_stop,
                            args.launched, max_agents), indent=2))


if __name__ == "__main__":
    main()
