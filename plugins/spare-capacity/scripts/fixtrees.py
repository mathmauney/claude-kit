#!/usr/bin/env python3
"""Per-issue worktrees on bugfix/<n>-<slug> branches for /bug-fix. Teardown never deletes branches."""
import argparse
import json
import os
import re
import subprocess
import sys

import config
import worktrees

STALE_PATTERN = re.compile(r"/bug-fix/[A-Za-z0-9._-]+-[0-9]+$")
DRY_RUN_LINE = re.compile(r"^Removing worktrees/(\S+?):")


class BranchExists(ValueError):
    pass


def _git(repo_dir, *args):
    return subprocess.run(["git", "-C", repo_dir] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()


def slugify(title, max_len=40):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    slug = slug[:max_len].rstrip("-")
    return slug or "fix"


def branch_name(number, title):
    return "bugfix/%d-%s" % (int(number), slugify(title))


def _check_base(base):
    if os.path.basename(os.path.realpath(base)) != "bug-fix":
        raise ValueError("base must be a directory named bug-fix, got %s" % base)
    os.makedirs(base, exist_ok=True)
    return os.path.realpath(base)


def _listed_worktrees(repo_dir):
    out = _git(repo_dir, "worktree", "list", "--porcelain")
    return [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]


def _prunable(repo_dir):
    proc = subprocess.run(["git", "-C", repo_dir, "worktree", "prune", "--dry-run", "--verbose"],
                          capture_output=True, text=True, check=True)
    names = [m.group(1) for m in (DRY_RUN_LINE.match(l) for l in (proc.stdout + proc.stderr).splitlines()) if m]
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


def _safe_prune(repo_dir):
    paths = _prunable(repo_dir)
    if not paths:
        return []
    for path in paths:
        if path is None or not STALE_PATTERN.search(path):
            print("fixtrees: skipping git worktree prune in %s; it would drop %s"
                  % (repo_dir, path or "an unidentified entry"), file=sys.stderr)
            return []
    _git(repo_dir, "worktree", "prune")
    still = _listed_worktrees(repo_dir)
    return [p for p in paths if p not in still]


def prepare(base, repo_dir, default_branch):
    _check_base(base)
    removed = []
    for path in _listed_worktrees(repo_dir):
        if STALE_PATTERN.search(path):
            proc = subprocess.run(["git", "-C", repo_dir, "worktree", "remove", "--force", path],
                                  capture_output=True, text=True)
            if proc.returncode == 0:
                removed.append(path)
    removed.extend(p for p in _safe_prune(repo_dir) if p not in removed)
    _git(repo_dir, "fetch", "-q", "origin", default_branch)
    return removed


def _load_run(base):
    path = os.path.join(base, "run.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def _save_run(base, run):
    with open(os.path.join(base, "run.json"), "w") as f:
        json.dump(run, f, indent=2)


def add(base, repo_dir, repo, default_branch, number, title, setup_copies=(), python=None):
    base = _check_base(base)
    branch = branch_name(number, title)
    exists = subprocess.run(["git", "-C", repo_dir, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch],
                            capture_output=True, text=True)
    if exists.returncode == 0:
        raise BranchExists(branch)
    path = os.path.join(base, "%s-%d" % (repo, int(number)))
    _git(repo_dir, "worktree", "add", "-q", "-b", branch, path, "origin/" + default_branch)
    nm = os.path.join(repo_dir, "node_modules")
    if os.path.isdir(nm) and subprocess.run(["git", "-C", repo_dir, "ls-files", "--error-unmatch", "node_modules"],
                                            capture_output=True).returncode != 0:
        link = os.path.join(path, "node_modules")
        if not os.path.lexists(link):
            os.symlink(nm, link)
    worktrees.apply_setup_copies(repo_dir, path, setup_copies)
    info = {"repo": repo, "repo_dir": repo_dir, "path": path, "branch": branch, "default_branch": default_branch,
            "base_sha": _git(path, "rev-parse", "HEAD"), "toolchain": worktrees.toolchain(repo_dir, python)}
    run = _load_run(base)
    run["%s#%d" % (repo, int(number))] = info
    _save_run(base, run)
    return info


def teardown(base):
    result = {"removed": [], "failed": {}, "skipped": []}
    if not os.path.exists(os.path.join(base, "run.json")):
        return result
    base_real = os.path.realpath(base)
    for key, info in _load_run(base).items():
        path = info["path"]
        real = os.path.realpath(path)
        if not (real.startswith(base_real + os.sep) and STALE_PATTERN.search(real)):
            result["skipped"].append(path)
            continue
        repo_dir = info["repo_dir"]
        proc = subprocess.run(["git", "-C", repo_dir, "worktree", "remove", "--force", real],
                              capture_output=True, text=True)
        if proc.returncode == 0:
            result["removed"].append(path)
        else:
            result["failed"][path] = proc.stderr.strip()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["prepare", "add", "teardown"])
    p.add_argument("--base", required=True)
    p.add_argument("--repo")
    p.add_argument("--number", type=int)
    p.add_argument("--title-file")
    args = p.parse_args()
    if args.cmd == "teardown":
        print(json.dumps(teardown(args.base), indent=2))
        return
    repo = config.load()["repos"].get(args.repo)
    if repo is None:
        raise SystemExit("fixtrees.py: unknown repo %r" % args.repo)
    if args.cmd == "prepare":
        print(json.dumps(prepare(args.base, repo["path"], repo["default_branch"])))
    else:
        with open(args.title_file) as f:
            title = f.read().strip()
        try:
            print(json.dumps(add(args.base, repo["path"], args.repo, repo["default_branch"], args.number, title,
                                 repo["setup_copies"], repo["python"]), indent=2))
        except BranchExists as e:
            print(json.dumps({"error": "branch exists", "branch": str(e)}))
            sys.exit(3)


if __name__ == "__main__":
    main()
