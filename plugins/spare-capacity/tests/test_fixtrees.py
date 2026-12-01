import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import fixtrees as T  # noqa: E402
import worktrees as W  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", cwd] + list(args),
                          check=True, capture_output=True, text=True).stdout.strip()


class Slug(unittest.TestCase):
    def test_slug_basic_and_bounded(self):
        self.assertEqual(T.slugify("PUT /api/sim/run/<id> returns 500!"), "put-api-sim-run-id-returns-500")
        long = T.slugify("word " * 100)
        self.assertLessEqual(len(long), 40)
        self.assertFalse(long.endswith("-"))

    def test_slug_never_empty(self):
        self.assertEqual(T.slugify("!!! ✨ ???"), "fix")
        self.assertEqual(T.branch_name(7, "✨"), "bugfix/7-fix")


class Trees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.realpath(self.tmp.name)
        origin = os.path.join(root, "origin")
        os.makedirs(origin)
        git(origin, "init", "-q", "-b", "main")
        with open(os.path.join(origin, "a.py"), "w") as f:
            f.write("x = 1\n")
        git(origin, "add", ".")
        git(origin, "commit", "-q", "-m", "init")
        self.origin_sha = git(origin, "rev-parse", "HEAD")
        self.repos_root = os.path.join(root, "repos")
        os.makedirs(self.repos_root)
        subprocess.run(["git", "clone", "-q", origin, os.path.join(self.repos_root, "demo-api")], check=True)
        self.primary = os.path.join(self.repos_root, "demo-api")
        git(self.primary, "checkout", "-q", "-b", "my-feature")
        self.base = os.path.join(root, "scratch", "bug-fix")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_creates_branch_worktree_at_default_tip(self):
        T.prepare(self.base, self.primary, "main")
        info = T.add(self.base, self.primary, "demo-api", "main", 765, "Status KeyError")
        self.assertEqual(info["branch"], "bugfix/765-status-keyerror")
        self.assertEqual(info["base_sha"], self.origin_sha)
        self.assertTrue(info["path"].endswith("/bug-fix/demo-api-765"))
        self.assertEqual(git(info["path"], "branch", "--show-current"), "bugfix/765-status-keyerror")
        self.assertEqual(git(self.primary, "branch", "--show-current"), "my-feature")
        run = json.load(open(os.path.join(self.base, "run.json")))
        self.assertEqual(run["demo-api#765"]["repo"], "demo-api")

    def test_existing_branch_is_not_touched(self):
        git(self.primary, "branch", "bugfix/765-status-keyerror")
        before = git(self.primary, "rev-parse", "bugfix/765-status-keyerror")
        with self.assertRaises(T.BranchExists):
            T.add(self.base, self.primary, "demo-api", "main", 765, "Status KeyError")
        self.assertEqual(git(self.primary, "rev-parse", "bugfix/765-status-keyerror"), before)

    def test_teardown_removes_worktree_keeps_branch_with_commits(self):
        info = T.add(self.base, self.primary, "demo-api", "main", 765, "Status KeyError")
        with open(os.path.join(info["path"], "a.py"), "w") as f:
            f.write("x = 2\n")
        git(info["path"], "commit", "-qam", "Fix #765")
        tip = git(info["path"], "rev-parse", "HEAD")
        result = T.teardown(self.base)
        self.assertEqual(result["removed"], [info["path"]])
        self.assertFalse(os.path.exists(info["path"]))
        self.assertEqual(git(self.primary, "rev-parse", "bugfix/765-status-keyerror"), tip)

    def test_teardown_skips_paths_outside_base(self):
        mine = os.path.realpath(os.path.join(self.repos_root, "..", "my-wt"))
        git(self.primary, "worktree", "add", "-q", "--detach", mine, "HEAD")
        os.makedirs(self.base)
        with open(os.path.join(self.base, "run.json"), "w") as f:
            json.dump({"demo-api#1": {"repo": "demo-api", "path": mine}}, f)
        result = T.teardown(self.base)
        self.assertEqual(result["skipped"], [mine])
        self.assertIn(mine, git(self.primary, "worktree", "list"))

    def test_prepare_prunes_only_stale_bug_fix_worktrees(self):
        old = os.path.realpath(os.path.join(self.base, "..", "old", "bug-fix", "demo-api-9"))
        git(self.primary, "worktree", "add", "-q", "-b", "bugfix/9-old", old, "HEAD")
        mine = os.path.realpath(os.path.join(self.repos_root, "..", "my-wt"))
        git(self.primary, "worktree", "add", "-q", "--detach", mine, "HEAD")
        gone = os.path.realpath(os.path.join(self.repos_root, "..", "gone-wt"))
        git(self.primary, "worktree", "add", "-q", "--detach", gone, "HEAD")
        subprocess.run(["rm", "-rf", gone], check=True)
        removed = T.prepare(self.base, self.primary, "main")
        listing = git(self.primary, "worktree", "list", "--porcelain")
        self.assertIn(old, removed)
        self.assertNotIn(old, listing)
        self.assertIn(mine, listing)
        self.assertIn(gone, listing)
        self.assertTrue(git(self.primary, "rev-parse", "bugfix/9-old"))

    def test_node_modules_symlinked_when_untracked(self):
        os.makedirs(os.path.join(self.primary, "node_modules", "pkg"))
        info = T.add(self.base, self.primary, "demo-api", "main", 5, "x")
        link = os.path.join(info["path"], "node_modules")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(os.path.join(self.primary, "node_modules")))

    def test_no_symlink_without_node_modules(self):
        info = T.add(self.base, self.primary, "demo-api", "main", 6, "x")
        self.assertFalse(os.path.lexists(os.path.join(info["path"], "node_modules")))

    def test_base_must_be_named_bug_fix(self):
        with self.assertRaises(ValueError):
            T.add(os.path.join(self.base, "..", "other"), self.primary, "demo-api", "main", 1, "x")

    def test_toolchain_detection(self):
        self.assertEqual(W.toolchain(self.primary), {})
        venv = os.path.join(self.repos_root, ".venvs", "demo-api", "bin")
        os.makedirs(venv)
        py = os.path.join(venv, "python")
        with open(py, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(py, 0o755)
        self.assertEqual(W.toolchain(self.primary)["python"], py)


if __name__ == "__main__":
    unittest.main()
