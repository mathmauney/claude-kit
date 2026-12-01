#!/usr/bin/env python3
"""PR worktrees for /test-hunt: one test-hunt/<date> branch per repo, plus safe placement of new test files.

Teardown removes worktrees but never deletes branches.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import config
import worktrees

BASE_NAME = "test-hunt-pr"
STALE_PATTERN = re.compile(r"/test-hunt-pr/[A-Za-z0-9._-]+$")
TEST_NAME = re.compile(r"^(test_[A-Za-z0-9_]+|[A-Za-z0-9_]+_test)\.py$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PlaceError(ValueError):
    pass


def _git(repo_dir, *args):
    return subprocess.run(["git", "-C", repo_dir] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()


def _check_base(base):
    if os.path.basename(os.path.realpath(base)) != BASE_NAME:
        raise ValueError("base must be a directory named %s, got %s" % (BASE_NAME, base))
    os.makedirs(base, exist_ok=True)
    return os.path.realpath(base)


def _branch_taken(repo_dir, branch):
    local = subprocess.run(["git", "-C", repo_dir, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch],
                           capture_output=True)
    if local.returncode == 0:
        return True
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    remote = subprocess.run(["git", "-C", repo_dir, "ls-remote", "--exit-code", "--heads", "origin", branch],
                            capture_output=True, text=True, env=env)
    if remote.returncode == 0:
        return True
    if remote.returncode == 2:
        return False
    raise RuntimeError("git ls-remote failed for %s: %s" % (repo_dir, remote.stderr.strip()))


def branch_for(repo_dir, day):
    if not DAY.match(day):
        raise ValueError("day must be YYYY-MM-DD, got %r" % day)
    branch, k = "test-hunt/" + day, 2
    while _branch_taken(repo_dir, branch):
        branch, k = "test-hunt/%s-%d" % (day, k), k + 1
    return branch


def _load_run(base):
    path = os.path.join(base, "run.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def _save_run(base, run):
    with open(os.path.join(base, "run.json"), "w") as f:
        json.dump(run, f, indent=2)


def add(base, repo_dir, repo, sha, day, setup_copies=()):
    base = _check_base(base)
    run = _load_run(base)
    if repo in run:
        raise ValueError("%s already has a PR worktree at %s" % (repo, run[repo]["path"]))
    branch = branch_for(repo_dir, day)
    path = os.path.join(base, repo)
    _git(repo_dir, "worktree", "add", "-q", "-b", branch, path, sha)
    worktrees.apply_setup_copies(repo_dir, path, setup_copies)
    info = {"repo": repo, "repo_dir": repo_dir, "path": path, "branch": branch,
            "sha": _git(path, "rev-parse", "HEAD")}
    run[repo] = info
    _save_run(base, run)
    return info


def _inside(path, root):
    return path == root or path.startswith(root + os.sep)


def place(base, repo, src_dir, rel):
    base = _check_base(base)
    run = _load_run(base)
    if repo not in run:
        raise PlaceError("no PR worktree for %s" % repo)
    wt = run[repo]["path"]
    if os.path.islink(wt) or os.path.realpath(wt) != wt or not _inside(wt, base):
        raise PlaceError("recorded worktree %s is not a real path under the base" % wt)
    parts = rel.split("/")
    if os.path.isabs(rel) or ".." in parts or "" in parts or not TEST_NAME.match(parts[-1]):
        raise PlaceError("refusing test path %r" % rel)
    src_root = os.path.realpath(src_dir)
    src = os.path.join(src_root, *parts)
    if os.path.realpath(src) != src or os.path.islink(src) or not os.path.isfile(src):
        raise PlaceError("source %s is missing, not a regular file, or goes through a symlink" % src)
    root = os.path.realpath(run[repo]["path"])
    dest = os.path.join(root, *parts)
    if os.path.lexists(dest):
        raise PlaceError("%s already exists in %s" % (rel, repo))
    probe = os.path.dirname(dest)
    while not os.path.lexists(probe):
        probe = os.path.dirname(probe)
    if not _inside(os.path.realpath(probe), root):
        raise PlaceError("%s would land outside the worktree" % rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(src, dest)
    return rel


def teardown(base):
    result = {"removed": [], "failed": {}, "skipped": []}
    if not os.path.exists(os.path.join(base, "run.json")):
        return result
    base_real = os.path.realpath(base)
    kept = {}
    for repo, info in _load_run(base).items():
        path = info["path"]
        real = os.path.realpath(path)
        if not (real.startswith(base_real + os.sep) and STALE_PATTERN.search(real)):
            result["skipped"].append(path)
            kept[repo] = info
            continue
        if not os.path.lexists(path):
            continue
        proc = subprocess.run(["git", "-C", info["repo_dir"], "worktree", "remove", "--force", real],
                              capture_output=True, text=True)
        if proc.returncode == 0:
            result["removed"].append(path)
        else:
            result["failed"][path] = proc.stderr.strip()
            kept[repo] = info
    _save_run(base, kept)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["add", "place", "teardown"])
    p.add_argument("--base", required=True)
    p.add_argument("--repo")
    p.add_argument("--sha")
    p.add_argument("--day")
    p.add_argument("--src")
    p.add_argument("--rel-file", help="file holding one repo-relative test path")
    args = p.parse_args()
    if args.cmd == "add":
        repo = config.load()["repos"].get(args.repo)
        if repo is None:
            raise SystemExit("testtrees.py: unknown repo %r" % args.repo)
        print(json.dumps(add(args.base, repo["path"], args.repo, args.sha, args.day, repo["setup_copies"]), indent=2))
    elif args.cmd == "place":
        try:
            with open(args.rel_file) as f:
                rel = f.read().strip()
            print(json.dumps({"placed": place(args.base, args.repo, args.src, rel)}))
        except (OSError, ValueError) as e:
            print(json.dumps({"error": str(e)}))
            sys.exit(2)
    else:
        print(json.dumps(teardown(args.base), indent=2))


if __name__ == "__main__":
    main()
