#!/usr/bin/env python3
"""Throwaway detached worktrees for /bug-hunt and /test-hunt, one per repo at its fetched default branch."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import config

DEFAULT_NAME = "bug-hunt"
NAME_RE = re.compile(r"[a-z0-9-]+")
DRY_RUN_LINE = re.compile(r"^Removing worktrees/(\S+?):")


def stale_pattern(name):
    if not NAME_RE.fullmatch(name):
        raise ValueError("worktree set name must match [a-z0-9-]+, got %r" % name)
    return re.compile(r"/%s/[A-Za-z0-9._-]+$" % re.escape(name))


def _git(repo_dir, *args):
    return subprocess.run(["git", "-C", repo_dir] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()


def _listed_worktrees(repo_dir):
    out = _git(repo_dir, "worktree", "list", "--porcelain")
    return [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]


def _is_stale(path, name):
    return bool(stale_pattern(name).search(path))


def _prunable(repo_dir):
    """Worktree paths that a repo-wide `git worktree prune` would drop.

    An entry whose path cannot be determined is reported as None, which never matches.
    """
    proc = subprocess.run(["git", "-C", repo_dir, "worktree", "prune", "--dry-run", "--verbose"],
                          capture_output=True, text=True, check=True)
    names = []
    for line in (proc.stdout + proc.stderr).splitlines():
        m = DRY_RUN_LINE.match(line)
        if m:
            names.append(m.group(1))
    if not names:
        return []
    common = os.path.realpath(os.path.join(repo_dir, _git(repo_dir, "rev-parse", "--git-common-dir")))
    paths = []
    for name in names:
        try:
            with open(os.path.join(common, "worktrees", name, "gitdir")) as f:
                paths.append(os.path.dirname(f.read().strip()))
        except OSError:
            paths.append(None)
    return paths


def _safe_prune(repo_dir, name):
    """Run the repo-wide prune only if every entry it would drop is a stale worktree of this set.

    Returns the paths whose registrations were actually removed. Otherwise prunes nothing.
    """
    paths = _prunable(repo_dir)
    if not paths:
        return []
    for path in paths:
        if path is None or not _is_stale(path, name):
            print("worktrees: skipping git worktree prune in %s; it would drop %s"
                  % (repo_dir, path or "an unidentified entry"), file=sys.stderr)
            return []
    _git(repo_dir, "worktree", "prune")
    still_listed = _listed_worktrees(repo_dir)
    return [p for p in paths if p not in still_listed]


def prune_stale(repo_dir, name=DEFAULT_NAME):
    removed = []
    for path in _listed_worktrees(repo_dir):
        if _is_stale(path, name):
            proc = subprocess.run(["git", "-C", repo_dir, "worktree", "remove", "--force", path],
                                  capture_output=True, text=True)
            if proc.returncode == 0:
                removed.append(path)
    removed.extend(p for p in _safe_prune(repo_dir, name) if p not in removed)
    return removed


def toolchain(repo_dir, python=None):
    """Interpreters already installed for the primary checkout, which subagents may execute.

    A configured interpreter wins; otherwise look for .venv or venv in the checkout, then a shared
    <parent>/.venvs/<repo> venv."""
    found = {}
    shared = os.path.join(os.path.dirname(repo_dir), ".venvs", os.path.basename(repo_dir))
    candidates = [python] if python else [os.path.join(v, "bin", "python") for v in
                                          (os.path.join(repo_dir, ".venv"), os.path.join(repo_dir, "venv"), shared)]
    for exe in candidates:
        if os.path.isfile(exe) and os.access(exe, os.X_OK):
            found["python"] = exe
            break
    node_modules = os.path.join(repo_dir, "node_modules")
    if os.path.isdir(node_modules):
        found["node_modules"] = node_modules
    return found


def apply_setup_copies(repo_dir, worktree, copies):
    """Copy tracked templates to their untracked targets in a fresh worktree (e.g. a config template).

    Only a source tracked by git is copied, and an existing target is left alone."""
    done = []
    for src, dst in copies:
        tracked = subprocess.run(["git", "-C", worktree, "ls-files", "--error-unmatch", src],
                                 capture_output=True).returncode == 0
        target = os.path.join(worktree, dst)
        if tracked and not os.path.lexists(target):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(os.path.join(worktree, src), target)
            done.append(dst)
    return done


def setup(base, repos, name=DEFAULT_NAME):
    """repos maps a repo name to {"path", "default_branch", optional "python" and "setup_copies"}."""
    stale_pattern(name)
    if os.path.basename(os.path.realpath(base)) != name:
        raise ValueError("base must be a directory named %s, got %s" % (name, base))
    os.makedirs(base, exist_ok=True)
    base = os.path.realpath(base)
    run = {"base": base, "name": name, "repos": {}, "skipped": {}}
    for repo, cfg in sorted(repos.items()):
        repo_dir = cfg["path"]
        branch = cfg["default_branch"]
        try:
            if not os.path.isdir(os.path.join(repo_dir, ".git")):
                raise RuntimeError("no git checkout at %s" % repo_dir)
            prune_stale(repo_dir, name)
            _git(repo_dir, "fetch", "-q", "origin", branch)
            path = os.path.join(base, repo)
            _git(repo_dir, "worktree", "add", "-q", "--detach", path, "origin/" + branch)
            apply_setup_copies(repo_dir, path, cfg.get("setup_copies") or [])
            run["repos"][repo] = {"path": path, "repo_dir": repo_dir, "sha": _git(path, "rev-parse", "HEAD"),
                                  "branch": branch, "toolchain": toolchain(repo_dir, cfg.get("python"))}
        except (subprocess.CalledProcessError, RuntimeError) as e:
            detail = getattr(e, "stderr", None) or str(e)
            run["skipped"][repo] = detail.strip()[-500:]
    with open(os.path.join(base, "run.json"), "w") as f:
        json.dump(run, f, indent=2)
    return run


def teardown(base):
    result = {"removed": [], "failed": {}, "skipped": []}
    run_file = os.path.join(base, "run.json")
    if not os.path.exists(run_file):
        return result
    base_real = os.path.realpath(base)
    with open(run_file) as f:
        run = json.load(f)
    name = run.get("name", DEFAULT_NAME)
    for repo, info in run["repos"].items():
        path = info["path"]
        real = os.path.realpath(path)
        if not (real.startswith(base_real + os.sep) and _is_stale(real, name)):
            result["skipped"].append(path)
            continue
        repo_dir = info["repo_dir"]
        proc = subprocess.run(["git", "-C", repo_dir, "worktree", "remove", "--force", real],
                              capture_output=True, text=True)
        if proc.returncode == 0:
            result["removed"].append(path)
        else:
            result["failed"][path] = proc.stderr.strip()
        try:
            _safe_prune(repo_dir, name)
        except subprocess.CalledProcessError:
            pass
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["setup", "teardown"])
    p.add_argument("--base", required=True)
    p.add_argument("--name", default=DEFAULT_NAME, help="worktree set; the base dir must be named this")
    p.add_argument("--repos", default="", help="comma-separated repos (default: every repo with hunt enabled)")
    args = p.parse_args()
    if args.cmd == "setup":
        cfg = config.load()
        wanted = [r for r in args.repos.split(",") if r]
        unknown = [r for r in wanted if r not in cfg["repos"]]
        if unknown:
            raise SystemExit("worktrees.py: unknown repos %s" % ", ".join(unknown))
        names = wanted or [n for n, r in cfg["repos"].items() if r["hunt"]]
        print(json.dumps(setup(args.base, {n: cfg["repos"][n] for n in names}, args.name), indent=2))
    else:
        print(json.dumps(teardown(args.base), indent=2))


if __name__ == "__main__":
    main()
