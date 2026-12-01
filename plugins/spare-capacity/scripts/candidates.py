#!/usr/bin/env python3
"""Find /bug-fix candidates: open, opted-in (auto-fix label, bug-hunt ledger or bug-hunt body marker), unassigned, unlinked issues."""
import argparse
import json
import re
import subprocess
import sys

import config
import fixledger

# Set by configure(): repo name -> GitHub "owner/name", and every accepted short name -> repo name.
REPOS = {}
ALIASES = {}
LABEL = "auto-fix"
BLOCKED_LABEL = "needs-decision"  # removing it bumps updatedAt, so a skipped issue is retried
FIELDS = "number,title,labels,assignees,updatedAt,createdAt,state,url,closedByPullRequestsReferences"
ISSUE_URL = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)")
HASH_REF = re.compile(r"(?<![\w/])#(\d+)\b")
CROSS_REF = re.compile(r"(?<![\w/-])(?:([\w.-]+)/)?([\w.-]+)#(\d+)\b")
HEAD_REF = re.compile(r"^(?:bugfix/)?(\d+)-")
# The closing line /bug-hunt writes into every issue it files (also used for /test-hunt findings).
HUNT_MARKER = re.compile(r"Found by an automated (?:bug|test) hunt", re.I)


def configure(repos, aliases, labels=None):
    """repos: repo name -> "owner/name"; aliases: short name -> repo name; labels: config labels."""
    global LABEL, BLOCKED_LABEL
    REPOS.clear()
    REPOS.update(repos)
    ALIASES.clear()
    ALIASES.update({a: r for a, r in aliases.items() if r in repos})
    ALIASES.update({r: r for r in repos})
    if labels:
        LABEL, BLOCKED_LABEL = labels["auto_fix"], labels["needs_decision"]


def _repo_for_slug(slug):
    for repo, s in REPOS.items():
        if s.lower() == slug.lower():
            return repo
    return None


def _repo_for_ref(owner, name):
    if owner:
        return _repo_for_slug("%s/%s" % (owner, name))
    return ALIASES.get(name)


def normalize_ref(ref):
    m = re.match(r"^(?:([\w.-]+)/)?([\w.-]+)#(\d+)$", ref.strip())
    if not m:
        raise ValueError("issue ref must look like <repo>#765, <alias>#765 or owner/name#765, got %r" % ref)
    repo = _repo_for_ref(m.group(1), m.group(2))
    if repo is None:
        raise ValueError("unknown repo in issue ref %r (expected one of: %s)" % (ref, ", ".join(sorted(ALIASES))))
    return "%s#%s" % (repo, m.group(3))


def hunt_filed_keys(hunt_ledger):
    keys = set()
    for f in hunt_ledger.get("findings", {}).values():
        if f.get("status") == "filed" and f.get("issue"):
            m = ISSUE_URL.search(f["issue"])
            repo = m and _repo_for_slug(m.group(1))
            if repo:
                keys.add("%s#%s" % (repo, m.group(2)))
    return keys


def extract_refs(repo, body, head_ref):
    refs = set()
    text = body or ""
    for m in ISSUE_URL.finditer(text):
        other = _repo_for_slug(m.group(1))
        if other:
            refs.add("%s#%s" % (other, m.group(2)))
    stripped = ISSUE_URL.sub("", text)
    for m in CROSS_REF.finditer(stripped):
        other = _repo_for_ref(m.group(1), m.group(2))
        if other:
            refs.add("%s#%s" % (other, m.group(3)))
    for m in HASH_REF.finditer(stripped):
        refs.add("%s#%s" % (repo, m.group(1)))
    m = HEAD_REF.match(head_ref or "")
    if m:
        refs.add("%s#%s" % (repo, m.group(1)))
    return refs


def select(issues, hunt_keys, fix_ledger, open_pr_refs, only=None):
    wanted = set(normalize_ref(r) for r in only) if only else None
    candidates, excluded = [], []
    for it in issues:
        key = "%s#%d" % (it["repo"], it["number"])
        if wanted is not None and key not in wanted:
            continue
        labelled = any(l.get("name") == LABEL for l in it.get("labels", []))
        if wanted is not None:
            source = "requested"  # an explicit request waives the opt-in rule only
        else:
            source = "bug-hunt" if key in hunt_keys else ("label" if labelled else None)
        if it.get("state") != "OPEN":
            reason = "not open"
        elif source is None:
            reason = "not opted in"
        elif any(l.get("name") == BLOCKED_LABEL for l in it.get("labels", [])):
            reason = "needs decision"
        elif it.get("assignees"):
            reason = "assigned"
        elif it.get("closedByPullRequestsReferences"):
            reason = "linked PR"
        elif key in open_pr_refs:
            reason = "open PR references it"
        elif not fixledger.should_attempt(fix_ledger, key, it["updatedAt"]):
            reason = "already attempted"
        else:
            reason = None
        if reason:
            excluded.append({"key": key, "reason": reason})
            continue
        candidates.append({"key": key, "repo": it["repo"], "number": it["number"], "title": it["title"],
                           "url": it["url"], "updatedAt": it["updatedAt"], "source": source,
                           "_created": it.get("createdAt", "")})
    if wanted is not None:
        present = set("%s#%d" % (it["repo"], it["number"]) for it in issues)
        for key in sorted(wanted - present):
            excluded.append({"key": key, "reason": "not found"})
    candidates.sort(key=lambda c: (0 if c["source"] == "bug-hunt" else 1, c["_created"]))
    for c in candidates:
        del c["_created"]
    return candidates, excluded


def _gh(args):
    proc = subprocess.run(["gh"] + args, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[-300:])
    return json.loads(proc.stdout or "[]")


def _collect_repo(repo, hunt_keys, requested=()):
    """Return (issues, pr_refs, label_missing, marked_keys) for one repo; raises RuntimeError if any gh call fails.

    marked_keys are issues whose body carries the /bug-hunt marker, whether or not the hunt ledger knows them.

    A requested issue that gh cannot fetch is left out (select reports it as "not found")."""
    full = REPOS[repo]
    labels = _gh(["label", "list", "--repo", full, "--search", LABEL, "--json", "name"])
    missing = not any(l["name"] == LABEL for l in labels)
    if missing:
        labelled = []
    else:
        labelled = _gh(["issue", "list", "--repo", full, "--state", "open", "--label", LABEL,
                        "--limit", "200", "--json", FIELDS])
    seen = {i["number"] for i in labelled}
    marked = set()
    for i in _gh(["issue", "list", "--repo", full, "--state", "open", "--search", '"Found by an automated" in:body',
                  "--limit", "300", "--json", FIELDS + ",body"]):
        if not HUNT_MARKER.search(i.pop("body", None) or ""):
            continue  # search is fuzzy; only the exact marker counts
        marked.add("%s#%d" % (repo, i["number"]))
        if i["number"] not in seen:
            labelled.append(i)
            seen.add(i["number"])
    for key in sorted(k for k in hunt_keys if k.startswith(repo + "#")):
        n = int(key.split("#")[1])
        if n not in seen:
            labelled.append(_gh(["issue", "view", str(n), "--repo", full, "--json", FIELDS]))
    seen = {i["number"] for i in labelled}
    for key in sorted(k for k in requested if k.startswith(repo + "#")):
        n = int(key.split("#")[1])
        if n not in seen:
            try:
                labelled.append(_gh(["issue", "view", str(n), "--repo", full, "--json", FIELDS]))
            except RuntimeError:
                pass
    for i in labelled:
        i["repo"] = repo
    pr_refs = set()
    for pr in _gh(["pr", "list", "--repo", full, "--state", "open", "--limit", "200",
                   "--json", "number,body,headRefName"]):
        pr_refs |= extract_refs(repo, pr.get("body"), pr.get("headRefName"))
    return labelled, pr_refs, missing, marked


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--only", nargs="*", default=None)
    p.add_argument("--fix-ledger", default=None, help="defaults to the configured Bug Fix ledger")
    p.add_argument("--hunt-ledger", default=None, help="defaults to the configured Bug Hunt ledger")
    args = p.parse_args()
    try:
        cfg = config.load()
    except config.ConfigError as e:
        print("candidates.py: %s" % e, file=sys.stderr)
        sys.exit(2)
    configure({n: r["github"] for n, r in cfg["repos"].items() if r["fix"]}, cfg["aliases"], cfg["labels"])
    if not REPOS:
        print("candidates.py: no repo has a github slug with fix enabled", file=sys.stderr)
        sys.exit(2)
    args.fix_ledger = args.fix_ledger or cfg["ledgers"]["bug_fix"]
    args.hunt_ledger = args.hunt_ledger or cfg["ledgers"]["bug_hunt"]
    requested = []
    if args.only:
        try:
            requested = [normalize_ref(r) for r in args.only]
        except ValueError as e:
            print("candidates.py: %s" % e, file=sys.stderr)
            sys.exit(2)

    try:
        with open(args.hunt_ledger) as f:
            hunt = json.load(f)
    except OSError:
        hunt = {}
    hunt_keys = hunt_filed_keys(hunt)
    label_missing, errors, issues, pr_refs = [], {}, [], set()
    for repo in REPOS:
        # Fail closed: a repo contributes nothing unless every gh call for it succeeds.
        try:
            repo_issues, repo_refs, missing, marked = _collect_repo(repo, hunt_keys, requested)
        except RuntimeError as e:
            errors[repo] = str(e)
            continue
        if missing:
            label_missing.append(repo)
        issues.extend(repo_issues)
        pr_refs |= repo_refs
        hunt_keys |= marked
    cands, excl = select(issues, hunt_keys, fixledger.load(args.fix_ledger), pr_refs, requested or args.only)
    excl = [e for e in excl if not (e["reason"] == "not found" and e["key"].split("#")[0] in errors)]
    print(json.dumps({"candidates": cands, "excluded": excl, "label_missing": label_missing,
                      "errors": errors}, indent=2))


if __name__ == "__main__":
    main()
