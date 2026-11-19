#!/usr/bin/env python3
"""usage-guard pacing: decide go / wrap-up / stop from the desktop app's get_usage plan data.

  pace.py check    stdin: get_usage JSON (or just its "plan" part). Prints "<verdict>: <reason>".
  pace.py remind   run by the UserPromptSubmit hook. Prints a reminder, or nothing during a quiet period.

The rule (see docs/specs/2026-11-11-usage-guard-design.md): for each window, project usage at reset
as used + rate * time_left, rate being the faster of the window's average and the recent rate.
Weekly windows count only working time (config.json beside the state file, Mon-Fri 08-17 by default),
so a reset overnight is not projected at the day's pace; working late adds the next hour.
stop at used >= 99, wrap-up at projected >= 100 once used >= 80, otherwise go.
"""
import datetime as dt
import json
import os
import sys
import time

STOP_AT = 99.0
LIMIT = 100.0
WRAP_FLOOR = 80.0  # below this, heavy use early in a window never triggers wrap-up
NEAR_FLOOR = WRAP_FLOOR - 10
RECENT_MIN_S = 10 * 60
RECENT_MAX_S = 60 * 60
SAME_RESET_S = 120
QUIET_S = 15 * 60
QUIET_BELOW = 85.0
KEEP_S = 8 * 24 * 3600
KEEP_N = 500
RANK = {"unknown": 0, "go": 0, "wrap-up": 1, "stop": 2}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_WORK = {"work_days": DAYS[:5], "work_hours": [8, 17]}


def home():
    return os.environ.get("USAGE_GUARD_HOME") or os.path.join(os.path.expanduser("~"), ".claude", "usage-guard")


def state_path():
    return os.path.join(home(), "state.json")


def load_schedule():
    """Working time from config.json, in local time; None when "work_hours" is null (every hour counts)."""
    config = dict(DEFAULT_WORK)
    try:
        with open(os.path.join(home(), "config.json"), encoding="utf-8") as f:
            config.update(json.load(f))
    except (OSError, ValueError):
        pass
    if config["work_hours"] is None:
        return None
    start, end = config["work_hours"]
    return {"days": [DAYS.index(d.lower()[:3]) for d in config["work_days"]],
            "start": float(start), "end": float(end), "tz": None}


def working_seconds(a, b, sched):
    """Seconds between a and b that fall in the schedule's working hours."""
    total = 0.0
    day = dt.datetime.fromtimestamp(a, sched["tz"]).replace(hour=0, minute=0, second=0, microsecond=0)
    while day.timestamp() < b:
        if day.weekday() in sched["days"]:
            start = (day + dt.timedelta(hours=sched["start"])).timestamp()
            end = (day + dt.timedelta(hours=sched["end"])).timestamp()
            total += max(0.0, min(b, end) - max(a, start))
        day = (day + dt.timedelta(days=1, hours=12)).replace(hour=0)  # steps over DST changes
    return total


def load_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    path = state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, path)


def parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def window_length(label):
    low = label.lower()
    if low.startswith("5-hour"):
        return 5 * 3600.0
    if low.startswith("weekly"):
        return 7 * 24 * 3600.0
    return None


def fmt_dur(seconds):
    m = int(max(seconds, 0) // 60)
    d, m = divmod(m, 24 * 60)
    h, m = divmod(m, 60)
    if d:
        return "%dd %dh" % (d, h)
    if h:
        return "%dh %dm" % (h, m)
    return "%dm" % m


def recent_rate(readings, label, reset, used, now):
    """Percent per second since the oldest reading of this window taken 10-60 minutes ago."""
    best = None
    for r in readings:
        age = now - r["t"]
        if r["label"] != label or abs(r["reset"] - reset) > SAME_RESET_S:
            continue
        if RECENT_MIN_S <= age <= RECENT_MAX_S and (best is None or r["t"] < best["t"]):
            best = r
    if best is None:
        return None
    return max(0.0, (used - best["used"]) / (now - best["t"]))


def evaluate(plan, readings, now, sched=None):
    if plan.get("status") != "ok":
        return {"verdict": "unknown", "max_projected": None, "windows": [], "comfortable": False,
                "reason": "plan usage could not be read (status: %s); carry on" % plan.get("status")}
    credits = bool((plan.get("extraUsage") or {}).get("enabled"))
    windows = []
    for w in plan.get("windows") or []:
        label = w["label"]
        used = float(w["percentUsed"])
        reset = parse_time(w["resetsAt"])
        left = max(reset - now, 0.0)
        rates = []
        length = window_length(label)
        elapsed, ahead, work = (length or 0.0) - left, left, None
        if sched and length and label.lower().startswith("weekly"):
            # Usage comes in working hours, so pace the week by them.
            elapsed = working_seconds(reset - length, now, sched)
            work = working_seconds(now, reset, sched)
            if working_seconds(now, now + 1, sched) == 0:
                work += min(3600.0, left)  # working late: count the next hour
            ahead = work
        if length and elapsed > 0:
            rates.append(used / elapsed)
        recent = recent_rate(readings, label, reset, used, now)
        if recent is not None:
            rates.append(recent)
        projected = used + (max(rates) if rates else 0.0) * ahead
        if used >= STOP_AT:
            verdict = "stop"
        elif projected >= LIMIT and used >= WRAP_FLOOR:
            verdict = "wrap-up"
        else:
            verdict = "go"
        windows.append({"label": label, "used": used, "reset": reset, "left": left,
                        "projected": projected, "verdict": verdict, "work": work})
    if not windows:
        return {"verdict": "unknown", "max_projected": None, "windows": [], "comfortable": False,
                "reason": "no limit windows reported; carry on"}

    worst = max(windows, key=lambda w: (RANK[w["verdict"]], w["projected"]))
    v, lab, used, left = worst["verdict"], worst["label"], worst["used"], fmt_dur(worst["left"])
    if worst["work"] is not None:
        left += " (%s working)" % fmt_dur(worst["work"])
    if v == "stop":
        tail = "continuing would spend extra-usage credits" if credits else "work halts at 100% until reset"
        reason = "%s at %.0f%%, resets in %s; %s" % (lab, used, left, tail)
    elif v == "wrap-up":
        reason = "%s projected %.0f%% before it resets in %s (now %.0f%%)" % (lab, worst["projected"], left, used)
    else:
        reason = "on pace; closest is %s, projected %.0f%% at reset in %s (now %.0f%%)" % (
            lab, worst["projected"], left, used)
    # Comfortable = no window is both near the floor and near the limit; earns a quiet period.
    comfortable = v == "go" and all(w["used"] < NEAR_FLOOR or w["projected"] < QUIET_BELOW for w in windows)
    return {"verdict": v, "reason": reason, "windows": windows, "comfortable": comfortable,
            "max_projected": max(w["projected"] for w in windows)}


def remind_text(state, now, script):
    last = state.get("last_check")
    if last and now - last["t"] < QUIET_S and last["verdict"] == "go" and last.get("comfortable"):
        return ""
    # The interpreter running this hook, since macOS has python3 but no python.
    cmd = '"%s" "%s" check' % (sys.executable.replace("\\", "/"), script.replace("\\", "/"))
    text = ("usage-guard: before working on this, call mcp__ccd_session_mgmt__get_usage and pipe its JSON "
            "into `%s` (heredoc on stdin), then act on the verdict as the usage-guard skill says." % cmd)
    if last and last["verdict"] in ("wrap-up", "stop"):
        text += " Last check (%s ago) said %s." % (fmt_dur(now - last["t"]), last["verdict"])
    return text


def cmd_check():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    # The whole get_usage result, or its "plan" object, whose own "plan" is the plan's name.
    plan = data["plan"] if isinstance(data.get("plan"), dict) else data
    now = time.time()
    state = load_state()
    readings = [r for r in state.get("readings", []) if now - r["t"] <= KEEP_S]
    result = evaluate(plan, readings, now, load_schedule())
    for w in result["windows"]:
        readings.append({"t": now, "label": w["label"], "reset": w["reset"], "used": w["used"]})
    state["readings"] = readings[-KEEP_N:]
    state["last_check"] = {"t": now, "verdict": result["verdict"], "max_projected": result["max_projected"],
                           "comfortable": result["comfortable"]}
    save_state(state)
    print("%s: %s" % (result["verdict"], result["reason"]))


def cmd_remind():
    try:
        sys.stdin.read()  # hook input, unused
    except Exception:
        pass
    text = remind_text(load_state(), time.time(), os.path.abspath(__file__))
    if text:
        print(text)


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(argv) != 2 or argv[1] not in ("check", "remind"):
        sys.stderr.write(__doc__)
        return 2
    cmd_check() if argv[1] == "check" else cmd_remind()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
