#!/usr/bin/env python3
"""Attempt history for /bug-fix, keyed "<repo>#<number>"."""
import argparse
import json
import os
from datetime import datetime, timezone

import config

STATUSES = {"skipped", "dropped", "fixed", "pr-opened", "declined"}
NEEDS_REASON = {"skipped", "dropped"}


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def save(path, ledger):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(ledger, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def record(ledger, key, status, now, branch=None, pr=None, reason=""):
    if status not in STATUSES:
        raise ValueError("unknown status %r" % status)
    if status in NEEDS_REASON and not reason.strip():
        raise ValueError("status %r needs a reason" % status)
    ledger[key] = {"status": status, "attempted_at": _iso(now), "branch": branch, "pr": pr,
                   "reason": reason.strip()}


def should_attempt(ledger, key, updated_at):
    entry = ledger.get(key)
    if entry is None:
        return True
    if entry["status"] == "pr-opened":
        return False
    return _parse(updated_at) > _parse(entry["attempted_at"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", default=None, help="defaults to the configured Bug Fix ledger")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("--key", required=True)
    r = sub.add_parser("record")
    r.add_argument("--key", required=True)
    r.add_argument("--status", required=True)
    r.add_argument("--branch", default=None)
    r.add_argument("--pr", default=None)
    r.add_argument("--reason-file", default=None)
    s = sub.add_parser("should-attempt")
    s.add_argument("--key", required=True)
    s.add_argument("--updated-at", required=True)
    args = p.parse_args()
    args.ledger = args.ledger or config.load()["ledgers"]["bug_fix"]

    led = load(args.ledger)
    if args.cmd == "get":
        print(json.dumps(led.get(args.key)))
    elif args.cmd == "record":
        reason = ""
        if args.reason_file:
            with open(args.reason_file) as f:
                reason = f.read()
        record(led, args.key, args.status, datetime.now(timezone.utc), args.branch, args.pr, reason)
        save(args.ledger, led)
    elif args.cmd == "should-attempt":
        print("true" if should_attempt(led, args.key, args.updated_at) else "false")


if __name__ == "__main__":
    main()
