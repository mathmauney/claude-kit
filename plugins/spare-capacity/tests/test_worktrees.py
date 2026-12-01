import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import worktrees as W  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", cwd] + list(args),
                          check=True, capture_output=True, text=True).stdout.strip()


class Worktrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.realpath(self.tmp.name)
        self.origin = os.path.join(root, "origin")
        os.makedirs(self.origin)
        git(self.origin, "init", "-q", "-b", "main")
        with open(os.path.join(self.origin, "a.py"), "w") as f:
            f.write("x = 1\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-q", "-m", "main")
        git(self.origin, "checkout", "-q", "-b", "release")
        with open(os.path.join(self.origin, "b.py"), "w") as f:
            f.write("y = 2\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-q", "-m", "release")
        self.release_sha = git(self.origin, "rev-parse", "HEAD")
        git(self.origin, "checkout", "-q", "main")
        self.repos_root = os.path.join(root, "repos")
        os.makedirs(self.repos_root)
        subprocess.run(["git", "clone", "-q", self.origin, os.path.join(self.repos_root, "demo-x")], check=True)
        self.primary = os.path.join(self.repos_root, "demo-x")
        git(self.primary, "checkout", "-q", "-b", "my-feature")
        self.base = os.path.join(root, "scratch", "bug-hunt")

    def tearDown(self):
        self.tmp.cleanup()

    def test_setup_copies_tracked_template_once(self):
        os.makedirs(os.path.join(self.origin, "conf"))
        with open(os.path.join(self.origin, "conf", "app.yml.template"), "w") as f:
            f.write("key: dummy\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-q", "-m", "template")
        copies = [["conf/app.yml.template", "conf/app.yml"], ["missing.template", "missing"]]
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main", "setup_copies": copies}})
        wt = run["repos"]["demo-x"]["path"]
        with open(os.path.join(wt, "conf", "app.yml")) as f:
            self.assertEqual(f.read(), "key: dummy\n")
        self.assertFalse(os.path.exists(os.path.join(wt, "missing")))
        with open(os.path.join(wt, "conf", "app.yml"), "w") as f:
            f.write("edited\n")
        self.assertEqual(W.apply_setup_copies(self.primary, wt, copies), [])

    def test_setup_checks_out_default_branch_detached(self):
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "release"}})
        info = run["repos"]["demo-x"]
        self.assertEqual(info["sha"], self.release_sha)
        self.assertTrue(os.path.exists(os.path.join(info["path"], "b.py")))
        self.assertEqual(git(self.primary, "branch", "--show-current"), "my-feature")
        self.assertTrue(os.path.exists(os.path.join(self.base, "run.json")))

    def test_toolchain_empty_without_venv_or_node_modules(self):
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        self.assertEqual(run["repos"]["demo-x"]["toolchain"], {})

    def test_toolchain_records_primary_venv_python_and_node_modules(self):
        venv_bin = os.path.join(self.primary, ".venv", "bin")
        os.makedirs(venv_bin)
        py = os.path.join(venv_bin, "python")
        with open(py, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(py, 0o755)
        os.makedirs(os.path.join(self.primary, "node_modules", ".bin"))
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        tc = run["repos"]["demo-x"]["toolchain"]
        self.assertEqual(tc["python"], py)
        self.assertEqual(tc["node_modules"], os.path.join(self.primary, "node_modules"))

    def test_toolchain_falls_back_to_shared_venvs_dir(self):
        venv_bin = os.path.join(self.repos_root, ".venvs", "demo-x", "bin")
        os.makedirs(venv_bin)
        py = os.path.join(venv_bin, "python")
        with open(py, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(py, 0o755)
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        self.assertEqual(run["repos"]["demo-x"]["toolchain"]["python"], py)

    def test_toolchain_ignores_non_executable_python(self):
        venv_bin = os.path.join(self.primary, ".venv", "bin")
        os.makedirs(venv_bin)
        with open(os.path.join(venv_bin, "python"), "w") as f:
            f.write("not executable\n")
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        self.assertNotIn("python", run["repos"]["demo-x"]["toolchain"])

    def test_missing_repo_is_skipped_not_fatal(self):
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"},
                                               "demo-gone": {"path": os.path.join(self.repos_root, "demo-gone"), "default_branch": "main"}})
        self.assertIn("demo-x", run["repos"])
        self.assertIn("demo-gone", run["skipped"])

    def test_teardown_removes_worktrees(self):
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        path = run["repos"]["demo-x"]["path"]
        result = W.teardown(self.base)
        self.assertEqual(result["removed"], [path])
        self.assertEqual(result["failed"], {})
        self.assertFalse(os.path.exists(path))
        self.assertNotIn(path, git(self.primary, "worktree", "list"))

    def test_user_worktree_with_missing_dir_stays_registered(self):
        user = os.path.realpath(os.path.join(self.repos_root, "..", "my-deleted-worktree"))
        git(self.primary, "worktree", "add", "-q", "--detach", user, "HEAD")
        shutil.rmtree(user)
        W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        self.assertIn(user, git(self.primary, "worktree", "list", "--porcelain"))
        W.teardown(self.base)
        self.assertIn(user, git(self.primary, "worktree", "list", "--porcelain"))

    def test_teardown_skips_path_outside_base(self):
        W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        user = os.path.realpath(os.path.join(self.repos_root, "..", "my-own-worktree"))
        git(self.primary, "worktree", "add", "-q", "--detach", user, "HEAD")
        run_file = os.path.join(self.base, "run.json")
        with open(run_file) as f:
            data = json.load(f)
        data["repos"]["demo-x"]["path"] = user
        with open(run_file, "w") as f:
            json.dump(data, f)
        result = W.teardown(self.base)
        self.assertTrue(os.path.isdir(user))
        self.assertIn(user, git(self.primary, "worktree", "list", "--porcelain"))
        self.assertIn(user, result["skipped"])
        self.assertEqual(result["removed"], [])

    def test_setup_rejects_base_not_named_bug_hunt(self):
        base = os.path.join(os.path.dirname(self.base), "not-bug-hunt")
        with self.assertRaises(ValueError):
            W.setup(base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        self.assertFalse(os.path.exists(base))

    def test_stale_bug_hunt_worktree_pruned_but_others_kept(self):
        old_base = os.path.join(os.path.dirname(self.base), "..", "old-session", "bug-hunt")
        old = os.path.realpath(os.path.join(old_base, "demo-x"))
        git(self.primary, "worktree", "add", "-q", "--detach", old, "HEAD")
        mine = os.path.realpath(os.path.join(self.repos_root, "..", "my-own-worktree"))
        git(self.primary, "worktree", "add", "-q", "--detach", mine, "HEAD")
        W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        listing = git(self.primary, "worktree", "list")
        self.assertNotIn(old, listing)
        self.assertIn(mine, listing)

    def _add(self, *parts):
        path = os.path.realpath(os.path.join(os.path.dirname(self.base), "..", *parts))
        git(self.primary, "worktree", "add", "-q", "--detach", path, "HEAD")
        return path

    def test_named_setup_requires_matching_base(self):
        with self.assertRaises(ValueError):
            W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}}, name="test-hunt")

    def test_invalid_name_rejected(self):
        base = os.path.join(os.path.dirname(self.base), "..")
        with self.assertRaises(ValueError):
            W.setup(base, {"demo-x": {"path": self.primary, "default_branch": "main"}}, name="..")

    def test_test_hunt_leaves_bug_hunt_worktrees_alone(self):
        other = self._add("old-session", "bug-hunt", "demo-x")
        th_base = os.path.join(os.path.dirname(self.base), "test-hunt")
        run = W.setup(th_base, {"demo-x": {"path": self.primary, "default_branch": "main"}}, name="test-hunt")
        self.assertEqual(run["name"], "test-hunt")
        self.assertIn(other, git(self.primary, "worktree", "list"))
        result = W.teardown(th_base)
        self.assertEqual(result["removed"], [run["repos"]["demo-x"]["path"]])
        self.assertIn(other, git(self.primary, "worktree", "list"))

    def test_bug_hunt_leaves_test_hunt_and_pr_worktrees_alone(self):
        th = self._add("old-session", "test-hunt", "demo-x")
        pr = self._add("old-session", "test-hunt-pr", "demo-x")
        W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        listing = git(self.primary, "worktree", "list")
        self.assertIn(th, listing)
        self.assertIn(pr, listing)

    def test_test_hunt_prunes_own_stale_but_not_pr_worktrees(self):
        th = self._add("old-session", "test-hunt", "demo-x")
        pr = self._add("old-session", "test-hunt-pr", "demo-x")
        th_base = os.path.join(os.path.dirname(self.base), "test-hunt")
        W.setup(th_base, {"demo-x": {"path": self.primary, "default_branch": "main"}}, name="test-hunt")
        listing = git(self.primary, "worktree", "list")
        self.assertNotIn(th, listing)
        self.assertIn(pr, listing)

    def test_teardown_of_run_json_without_name_defaults_to_bug_hunt(self):
        run = W.setup(self.base, {"demo-x": {"path": self.primary, "default_branch": "main"}})
        run_file = os.path.join(self.base, "run.json")
        with open(run_file) as f:
            data = json.load(f)
        del data["name"]
        with open(run_file, "w") as f:
            json.dump(data, f)
        result = W.teardown(self.base)
        self.assertEqual(result["removed"], [run["repos"]["demo-x"]["path"]])


if __name__ == "__main__":
    unittest.main()
