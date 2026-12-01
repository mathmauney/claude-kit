#!/usr/bin/env python3
"""Coverage ledger for /bug-hunt: hunt areas, area selection, finding fingerprints."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import date

import config

SOURCE_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".sql", ".sh", ".tf", ".hcl", ".yml", ".yaml"}
EXCLUDED_DIRS = {"tests", "test", "__tests__", "fixtures", "node_modules", "vendor", "dist", "build",
                 "generated", "__pycache__", "venv", "coverage"}
SPLIT_THRESHOLD = 40
NEVER_HUNTED_DAYS = 60
FILES_SUFFIX = "/(files)"


def load(path):
    if not os.path.exists(path):
        return {"repos": {}, "areas": {}, "findings": {}}
    with open(path) as f:
        return json.load(f)


def save(path, ledger):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(ledger, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def sync_repos(ledger, repos):
    """Register configured repos and keep their default branches current; per-repo ledger state is kept."""
    for name, branch in repos.items():
        ledger["repos"].setdefault(name, {})["default_branch"] = branch


def _is_source(path):
    parts = path.split("/")
    if any(p in EXCLUDED_DIRS or p.startswith(".") for p in parts[:-1]):
        return False
    name = parts[-1]
    if name.startswith("test_") or name.endswith("_test.py") or ".test." in name or ".spec." in name:
        return False
    return os.path.splitext(name)[1] in SOURCE_EXT


def derive_areas(files):
    by_top = {}
    for f in files:
        if not _is_source(f):
            continue
        parts = f.split("/")
        top = parts[0] if len(parts) > 1 else "(root)"
        by_top.setdefault(top, []).append(parts)
    areas = set()
    for top, items in by_top.items():
        if top != "(root)" and len(items) > SPLIT_THRESHOLD and any(len(p) > 2 for p in items):
            for p in items:
                areas.add("/".join(p[:2]) if len(p) > 2 else top + FILES_SUFFIX)
        else:
            areas.add(top)
    return sorted(areas)


def area_for_file(path, area_paths):
    parts = path.split("/")
    if len(parts) == 1:
        return "(root)" if "(root)" in area_paths else None
    parent = "/".join(parts[:-1])
    best = None
    for a in area_paths:
        if a.endswith(FILES_SUFFIX):
            if parent != a[: -len(FILES_SUFFIX)]:
                continue
        elif not path.startswith(a + "/"):
            continue
        if best is None or len(a) > len(best):
            best = a
    return best


def merge_areas(ledger, repo, area_paths):
    # Repos outside the repos map are never hunted; don't register them by tracking.
    meta = ledger["repos"].get(repo)
    if meta is None:
        meta = {}
    prefix = repo + ":"
    if "derived" in meta:
        derived = set(meta["derived"])
    else:
        # Existing ledger: treat the areas already present as derived.
        derived = {k[len(prefix):] for k in ledger["areas"] if k.startswith(prefix)}
    added = 0
    for a in area_paths:
        if a in derived:
            continue
        derived.add(a)
        key = prefix + a
        if key not in ledger["areas"]:
            ledger["areas"][key] = {"last_hunted": None, "runs": 0, "confirmed": 0, "rejected": 0}
        added += 1
    meta["derived"] = sorted(derived)
    return added


def count_churn(log_text, area_paths):
    counts = {}
    for commit in log_text.split("@@commit")[1:]:
        touched = set()
        for line in commit.splitlines():
            line = line.strip()
            if line:
                area = area_for_file(line, area_paths)
                if area:
                    touched.add(area)
        for area in touched:
            counts[area] = counts.get(area, 0) + 1
    return counts


def _score(entry, churn, today):
    if entry.get("last_hunted"):
        days = (today - date.fromisoformat(entry["last_hunted"])).days
    else:
        days = NEVER_HUNTED_DAYS
    return days * (1 + churn / 10.0)


def select(ledger, n, today, churn, focus=None, exclude=(), repos=None):
    tokens = focus.lower().split() if focus else []
    candidates = []
    for key, entry in ledger["areas"].items():
        repo = key.split(":", 1)[0]
        if repo not in ledger["repos"] or (repos is not None and repo not in repos):
            continue
        if key in exclude or not all(t in key.lower() for t in tokens):
            continue
        candidates.append((-_score(entry, churn.get(key, 0), today), key))
    return [key for _, key in sorted(candidates)[:n]]


def fingerprint(repo, file, summary):
    norm = re.sub(r"[^a-z0-9]+", " ", summary.lower()).strip()
    return hashlib.sha1(("%s|%s|%s" % (repo, file, norm)).encode()).hexdigest()[:12]


def record_area(ledger, key, today, confirmed, rejected):
    entry = ledger["areas"][key]
    entry["last_hunted"] = today.isoformat()
    entry["runs"] += 1
    entry["confirmed"] += confirmed
    entry["rejected"] += rejected


def record_finding(ledger, fp, status, today, repo, file, summary, issue=None, repro=None, report=None):
    # repro and report are paths relative to the Bug Hunt folder; a re-record without them keeps the old ones.
    old = ledger["findings"].get(fp, {})
    entry = {"status": status, "date": today.isoformat(), "repo": repo, "file": file, "summary": summary}
    if issue:
        entry["issue"] = issue
    for name, value in (("repro", repro), ("report", report)):
        if value or old.get(name):
            entry[name] = value or old[name]
    ledger["findings"][fp] = entry


def pending(ledger, repo=None, exclude=()):
    items = [dict(fp=fp, **f) for fp, f in ledger["findings"].items()
             if f.get("status") == "pending" and fp not in exclude and (repo is None or f.get("repo") == repo)]
    return sorted(items, key=lambda f: (f.get("date") or "", f["fp"]))


def _git(worktree, *args):
    return subprocess.run(["git", "-C", worktree] + list(args), check=True,
                          capture_output=True, text=True).stdout


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", default=None, help="defaults to the configured Bug Hunt ledger")
    sub = p.add_subparsers(dest="cmd", required=True)
    ini = sub.add_parser("init")
    ini.add_argument("--repos", default="", help="repos to register (default: every repo with hunt enabled)")
    d = sub.add_parser("derive")
    d.add_argument("--repo", required=True)
    d.add_argument("--worktree", required=True)
    s = sub.add_parser("select")
    s.add_argument("--n", type=int, required=True)
    s.add_argument("--worktrees", required=True)
    s.add_argument("--focus", default=None)
    s.add_argument("--exclude", default="")
    s.add_argument("--repos", default="")
    fpp = sub.add_parser("fingerprint")
    for name in ("--repo", "--file", "--summary"):
        fpp.add_argument(name, required=True)
    k = sub.add_parser("known")
    k.add_argument("--repo", required=True)
    pe = sub.add_parser("pending")
    pe.add_argument("--repo", default=None)
    pe.add_argument("--exclude", default="")
    ra = sub.add_parser("record-area")
    ra.add_argument("--area", required=True)
    ra.add_argument("--confirmed", type=int, default=0)
    ra.add_argument("--rejected", type=int, default=0)
    rf = sub.add_parser("record-finding")
    for name in ("--fp", "--status", "--repo", "--file", "--summary"):
        rf.add_argument(name, required=True)
    rf.add_argument("--issue", default=None)
    rf.add_argument("--repro", default=None)
    rf.add_argument("--report", default=None)
    args = p.parse_args()
    cfg = None
    if args.ledger is None or args.cmd == "init":
        cfg = config.load()
        args.ledger = args.ledger or cfg["ledgers"]["bug_hunt"]

    led = load(args.ledger)
    today = date.today()
    if args.cmd == "init":
        wanted = [r for r in args.repos.split(",") if r]
        unknown = [r for r in wanted if r not in cfg["repos"]]
        if unknown:
            raise SystemExit("ledger.py: unknown repos %s" % ", ".join(unknown))
        names = wanted or [n for n, r in cfg["repos"].items() if r["hunt"]]
        sync_repos(led, {n: cfg["repos"][n]["default_branch"] for n in names})
        save(args.ledger, led)
        print(args.ledger)
    elif args.cmd == "derive":
        files = _git(args.worktree, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
        added = merge_areas(led, args.repo, derive_areas(files))
        save(args.ledger, led)
        print(added)
    elif args.cmd == "select":
        repos = [r for r in args.repos.split(",") if r] or None
        churn = {}
        for repo in (repos or list(led["repos"])):
            wt = os.path.join(args.worktrees, repo)
            if not os.path.isdir(wt):
                continue
            paths = [key.split(":", 1)[1] for key in led["areas"] if key.startswith(repo + ":")]
            log = _git(wt, "log", "--since=30.days", "--format=tformat:@@commit", "--name-only", "HEAD")
            for area, count in count_churn(log, paths).items():
                churn["%s:%s" % (repo, area)] = count
        exclude = [e for e in args.exclude.split(",") if e]
        print(json.dumps(select(led, args.n, today, churn, args.focus, exclude, repos)))
    elif args.cmd == "fingerprint":
        fp = fingerprint(args.repo, args.file, args.summary)
        print(json.dumps({"fp": fp, "known": led["findings"].get(fp, {}).get("status")}))
    elif args.cmd == "known":
        print(json.dumps([dict(fp=fp, **f) for fp, f in led["findings"].items() if f.get("repo") == args.repo], indent=2))
    elif args.cmd == "pending":
        exclude = [e for e in args.exclude.split(",") if e]
        print(json.dumps(pending(led, args.repo, exclude), indent=2))
    elif args.cmd == "record-area":
        record_area(led, args.area, today, args.confirmed, args.rejected)
        save(args.ledger, led)
    elif args.cmd == "record-finding":
        record_finding(led, args.fp, args.status, today, args.repo, args.file, args.summary, args.issue,
                       args.repro, args.report)
        save(args.ledger, led)


if __name__ == "__main__":
    main()
