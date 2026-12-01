import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import testtrees as T  # noqa: E402

DAY = "2026-10-15"


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", cwd] + list(args),
                          check=True, capture_output=True, text=True).stdout.strip()


class TestTrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.realpath(self.tmp.name)
        self.origin = os.path.join(root, "origin")
        os.makedirs(os.path.join(self.origin, "tests"))
        git(self.origin, "init", "-q", "-b", "main")
        with open(os.path.join(self.origin, "tests", "test_old.py"), "w") as f:
            f.write("def test_old():\n    assert True\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-q", "-m", "first")
        self.sha = git(self.origin, "rev-parse", "HEAD")
        with open(os.path.join(self.origin, "later.py"), "w") as f:
            f.write("x = 1\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-q", "-m", "later")
        self.repos_root = os.path.join(root, "repos")
        os.makedirs(self.repos_root)
        self.primary = os.path.join(self.repos_root, "demo-x")
        subprocess.run(["git", "clone", "-q", self.origin, self.primary], check=True)
        git(self.primary, "checkout", "-q", "-b", "my-feature")
        self.base = os.path.join(root, "scratch", "test-hunt-pr")
        self.src = os.path.join(root, "vault-tests", "1")
        os.makedirs(os.path.join(self.src, "tests"))
        with open(os.path.join(self.src, "tests", "test_new.py"), "w") as f:
            f.write("def test_new():\n    assert 1 + 1 == 2\n")
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def _add(self):
        return T.add(self.base, self.primary, "demo-x", self.sha, DAY)

    def test_add_creates_branch_at_sha_without_touching_primary(self):
        info = self._add()
        self.assertEqual(info["branch"], "test-hunt/" + DAY)
        self.assertEqual(info["sha"], self.sha)
        self.assertEqual(git(info["path"], "branch", "--show-current"), "test-hunt/" + DAY)
        self.assertFalse(os.path.exists(os.path.join(info["path"], "later.py")))
        self.assertEqual(git(self.primary, "branch", "--show-current"), "my-feature")

    def test_add_suffixes_when_branch_exists_locally(self):
        git(self.primary, "branch", "test-hunt/" + DAY, self.sha)
        self.assertEqual(self._add()["branch"], "test-hunt/%s-2" % DAY)

    def test_add_suffixes_when_branch_exists_on_origin(self):
        git(self.origin, "branch", "test-hunt/" + DAY)
        git(self.origin, "branch", "test-hunt/%s-2" % DAY)
        self.assertEqual(self._add()["branch"], "test-hunt/%s-3" % DAY)

    def test_add_rejects_wrong_base_name(self):
        with self.assertRaises(ValueError):
            T.add(os.path.join(self.root, "scratch", "test-hunt"), self.primary, "demo-x", self.sha, DAY)

    def test_add_rejects_bad_day(self):
        with self.assertRaises(ValueError):
            T.add(self.base, self.primary, "demo-x", self.sha, "today")

    def test_add_twice_for_same_repo_rejected(self):
        self._add()
        with self.assertRaises(ValueError):
            self._add()

    def test_place_copies_new_test(self):
        info = self._add()
        self.assertEqual(T.place(self.base, "demo-x", self.src, "tests/test_new.py"), "tests/test_new.py")
        with open(os.path.join(info["path"], "tests", "test_new.py")) as f:
            self.assertIn("test_new", f.read())

    def test_place_creates_missing_dirs(self):
        info = self._add()
        os.makedirs(os.path.join(self.src, "pkg", "sub"))
        with open(os.path.join(self.src, "pkg", "sub", "test_deep.py"), "w") as f:
            f.write("def test_deep():\n    pass\n")
        T.place(self.base, "demo-x", self.src, "pkg/sub/test_deep.py")
        self.assertTrue(os.path.isfile(os.path.join(info["path"], "pkg", "sub", "test_deep.py")))

    def test_place_refuses_existing_file(self):
        self._add()
        os.makedirs(os.path.join(self.src, "tests"), exist_ok=True)
        with open(os.path.join(self.src, "tests", "test_old.py"), "w") as f:
            f.write("def test_clobber():\n    pass\n")
        with self.assertRaises(T.PlaceError):
            T.place(self.base, "demo-x", self.src, "tests/test_old.py")

    def test_place_refuses_bad_paths(self):
        self._add()
        for rel in ("/etc/test_x.py", "../test_x.py", "tests/../../test_x.py", "tests/helper.py", "tests/conftest.py"):
            with self.subTest(rel=rel), self.assertRaises(T.PlaceError):
                T.place(self.base, "demo-x", self.src, rel)

    def test_place_refuses_symlinked_source(self):
        self._add()
        secret = os.path.join(self.root, "secret.py")
        with open(secret, "w") as f:
            f.write("KEY = 'x'\n")
        os.symlink(secret, os.path.join(self.src, "tests", "test_link.py"))
        with self.assertRaises(T.PlaceError):
            T.place(self.base, "demo-x", self.src, "tests/test_link.py")

    def test_place_refuses_symlinked_dir_in_worktree(self):
        info = self._add()
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(info["path"], "evil"))
        os.makedirs(os.path.join(self.src, "evil"))
        with open(os.path.join(self.src, "evil", "test_e.py"), "w") as f:
            f.write("def test_e():\n    pass\n")
        with self.assertRaises(T.PlaceError):
            T.place(self.base, "demo-x", self.src, "evil/test_e.py")
        self.assertEqual(os.listdir(outside), [])

    def test_place_cli_reports_error_as_json(self):
        self._add()
        rel_file = os.path.join(self.root, "rel.txt")
        with open(rel_file, "w") as f:
            f.write("../test_x.py\n")
        proc = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "testtrees.py"), "place",
                               "--base", self.base, "--repo", "demo-x", "--src", self.src,
                               "--rel-file", rel_file], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stdout))

    def test_teardown_removes_worktree_keeps_branch(self):
        info = self._add()
        result = T.teardown(self.base)
        self.assertEqual(result["removed"], [info["path"]])
        self.assertFalse(os.path.exists(info["path"]))
        self.assertIn("test-hunt/" + DAY, git(self.primary, "branch", "--list", "test-hunt/*"))

    def test_teardown_skips_path_outside_base(self):
        self._add()
        mine = os.path.join(self.root, "my-own-worktree")
        git(self.primary, "worktree", "add", "-q", "--detach", mine, "HEAD")
        run_file = os.path.join(self.base, "run.json")
        with open(run_file) as f:
            data = json.load(f)
        data["demo-x"]["path"] = mine
        with open(run_file, "w") as f:
            json.dump(data, f)
        result = T.teardown(self.base)
        self.assertIn(mine, result["skipped"])
        self.assertTrue(os.path.isdir(mine))

    def _set_run_path(self, path):
        run_file = os.path.join(self.base, "run.json")
        with open(run_file) as f:
            data = json.load(f)
        data["demo-x"]["path"] = path
        with open(run_file, "w") as f:
            json.dump(data, f)

    def _run_place_cli(self, base, rel_text):
        rel_file = os.path.join(self.root, "rel-cli.txt")
        with open(rel_file, "w") as f:
            f.write(rel_text)
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "testtrees.py"), "place",
                               "--base", base, "--repo", "demo-x", "--src", self.src,
                               "--rel-file", rel_file], capture_output=True, text=True)

    def test_add_raises_when_origin_unreachable(self):
        git(self.primary, "remote", "set-url", "origin", "/nonexistent")
        with self.assertRaises(RuntimeError):
            self._add()

    def test_place_refuses_run_json_path_symlink(self):
        self._add()
        outside = os.path.join(self.root, "outside-wt")
        os.makedirs(outside)
        link = os.path.join(self.base, "demo-x-link")
        os.symlink(outside, link)
        self._set_run_path(link)
        with self.assertRaises(T.PlaceError):
            T.place(self.base, "demo-x", self.src, "tests/test_new.py")
        self.assertEqual(os.listdir(outside), [])

    def test_place_refuses_run_json_path_outside_base(self):
        self._add()
        outside = os.path.join(self.root, "outside-wt")
        os.makedirs(outside)
        self._set_run_path(outside)
        with self.assertRaises(T.PlaceError):
            T.place(self.base, "demo-x", self.src, "tests/test_new.py")
        self.assertEqual(os.listdir(outside), [])

    def test_teardown_drops_removed_entries_so_add_works_again(self):
        self._add()
        T.teardown(self.base)
        self.assertEqual(self._add()["branch"], "test-hunt/%s-2" % DAY)

    def test_second_teardown_is_noop(self):
        self._add()
        T.teardown(self.base)
        result = T.teardown(self.base)
        self.assertEqual(result["removed"], [])
        self.assertEqual(result["failed"], {})

    def test_teardown_drops_entry_whose_path_is_already_gone(self):
        info = self._add()
        subprocess.run(["rm", "-rf", info["path"]], check=True)
        result = T.teardown(self.base)
        self.assertEqual(result["failed"], {})
        self.assertEqual(T._load_run(self.base), {})

    def test_place_cli_reports_nul_byte_as_json(self):
        self._add()
        proc = self._run_place_cli(self.base, "tests/test_a\x00.py\n")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stdout))

    def test_place_cli_bad_base_name_reports_error_as_json(self):
        self._add()
        bad = os.path.join(self.root, "scratch", "not-the-base")
        proc = self._run_place_cli(bad, "tests/test_new.py\n")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stdout))


if __name__ == "__main__":
    unittest.main()
