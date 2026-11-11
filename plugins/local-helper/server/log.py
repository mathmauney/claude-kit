"""Usage log: one JSON object per line in <home>/usage.jsonl, plus a `report` command.

Standard library only and Python 3.7 compatible: the Read gate hook imports it.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

FOLLOW_UP_S = 120


def log_path(env=None):
    return os.path.join(config.home(env), "usage.jsonl")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def append(record, path=None):
    """Append one record. Never raises: a failed log write must not break a tool or the gate."""
    path = path or log_path()
    rec = dict(record)
    rec.setdefault("ts", now_iso())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except (OSError, TypeError, ValueError):
        pass


def _ts(rec):
    try:
        return dt.datetime.fromisoformat(rec["ts"]).timestamp()
    except (KeyError, ValueError, TypeError):
        return None


def read(path=None, since_s=None, now=None):
    path = path or log_path()
    now = time.time() if now is None else now
    out = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            t = _ts(rec) if isinstance(rec, dict) else None
            if t is None or (since_s is not None and t < now - since_s):
                continue
            rec["_t"] = t
            out.append(rec)
    return out


def parse_since(text):
    m = re.fullmatch(r"(\d+)([hd])", text.strip())
    if not m:
        raise ValueError("use a number followed by h or d, e.g. 12h or 7d")
    return int(m.group(1)) * (3600 if m.group(2) == "h" else 86400)


def _median(sorted_vals):
    n = len(sorted_vals)
    mid = n // 2
    if n % 2:
        return sorted_vals[mid]
    return (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0


def _pct(sorted_vals, q):
    """Nearest-rank percentile: the smallest value with at least q of the sample at or below it."""
    rank = int(math.ceil(q * len(sorted_vals)))
    return sorted_vals[max(rank - 1, 0)]


def _follow_up(deny, records):
    for r in records:
        start = r["_t"]
        if r.get("kind") == "tool":
            start -= float(r.get("secs") or 0)
        gap = start - deny["_t"]
        if r is deny or gap < 0 or gap > FOLLOW_UP_S or r.get("path") != deny.get("path"):
            continue
        if r.get("kind") == "tool" and r.get("tool") == "summarize_file":
            return "summarize"
        if r.get("kind") == "gate" and r.get("reason") == "ranged":
            return "ranged"
    return None


def report(records):
    tools = [r for r in records if r.get("kind") == "tool"]
    gates = [r for r in records if r.get("kind") == "gate"]
    lines = ["Tool calls"]
    by_tool = {}
    for r in tools:
        s = by_tool.setdefault(r.get("tool", "?"), {"calls": 0, "avoided": 0, "failed": 0})
        s["calls"] += 1
        s["avoided"] += int(r.get("est_claude_tokens_avoided") or 0)
        if not r.get("ok", True):
            s["failed"] += 1
    if not by_tool:
        lines.append("  none")
    for name in sorted(by_tool):
        s = by_tool[name]
        lines.append("  {}: {} calls, ~{:,} Claude tokens avoided, {} failed".format(
            name, s["calls"], s["avoided"], s["failed"]))
    secs = sorted(float(r["secs"]) for r in tools if r.get("ok", True) and r.get("secs") is not None)
    if secs:
        lines.append("  latency: median {:.1f}s, p90 {:.1f}s".format(_median(secs), _pct(secs, 0.9)))
    denies = [r for r in gates if r.get("decision") == "deny"]
    lines.append("Read gate")
    lines.append("  {} reads checked, {} denied ({:.0%})".format(
        len(gates), len(denies), len(denies) / len(gates) if gates else 0))
    if denies:
        outcomes = [_follow_up(d, records) for d in denies]
        summ, ranged = outcomes.count("summarize"), outcomes.count("ranged")
        lines.append("  after a deny: {} summarize_file, {} ranged Read, {} neither".format(
            summ, ranged, len(denies) - summ - ranged))
    lines.append("Total: ~{:,} Claude tokens avoided".format(sum(s["avoided"] for s in by_tool.values())))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="log.py", description="local-helper usage log")
    sub = parser.add_subparsers(dest="cmd")
    rep = sub.add_parser("report", help="summarize the usage log")
    rep.add_argument("--since", default=None, help="e.g. 12h or 7d")
    args = parser.parse_args(argv)
    if args.cmd != "report":
        parser.print_help()
        return 2
    since = parse_since(args.since) if args.since else None
    print(report(read(since_s=since)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
