import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import ledger as L  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

TODAY = date(2026, 10, 15)


class DeriveAreas(unittest.TestCase):
    def test_top_level_dirs_and_root(self):
        files = ["app.py", "api/routes.py", "api/models.py", "README.md", "tests/test_x.py", ".github/ci.yml"]
        self.assertEqual(L.derive_areas(files), ["(root)", "api"])

    def test_excludes_tests_and_generated(self):
        files = ["src/a.ts", "src/a.test.ts", "node_modules/x/i.js", "src/__tests__/b.ts", "dist/out.js"]
        self.assertEqual(L.derive_areas(files), ["src"])

    def test_large_dir_splits_one_level(self):
        files = ["backend/main.py"] + ["backend/meetings/m%d.py" % i for i in range(30)] + \
                ["backend/analysis/a%d.py" % i for i in range(15)]
        self.assertEqual(L.derive_areas(files), ["backend/(files)", "backend/analysis", "backend/meetings"])


class AreaForFile(unittest.TestCase):
    def test_longest_prefix_wins(self):
        areas = ["backend", "backend/meetings", "backend/(files)", "(root)"]
        self.assertEqual(L.area_for_file("backend/meetings/x.py", areas), "backend/meetings")
        self.assertEqual(L.area_for_file("backend/main.py", areas), "backend/(files)")
        self.assertEqual(L.area_for_file("backend/other/y.py", areas), "backend")
        self.assertEqual(L.area_for_file("setup.py", areas), "(root)")
        self.assertIsNone(L.area_for_file("docs/x.py", areas))


class MergeAndSelect(unittest.TestCase):
    def setUp(self):
        self.ledger = L.load("/nonexistent/coverage.json")
        L.sync_repos(self.ledger, {"demo-api": "main", "demo-engine": "main", "demo-ui": "main"})

    def test_empty_ledger_has_no_repos(self):
        self.assertEqual(L.load("/nonexistent/coverage.json")["repos"], {})

    def test_sync_repos_updates_branch_and_keeps_state(self):
        self.ledger["repos"]["demo-api"]["derived"] = ["api"]
        L.sync_repos(self.ledger, {"demo-api": "develop", "demo-new": "main"})
        self.assertEqual(self.ledger["repos"]["demo-api"], {"default_branch": "develop", "derived": ["api"]})
        self.assertEqual(self.ledger["repos"]["demo-new"], {"default_branch": "main"})
        self.assertIn("demo-ui", self.ledger["repos"])

    def test_merge_never_removes_hand_edits(self):
        L.merge_areas(self.ledger, "demo-api", ["api", "db"])
        self.ledger["areas"]["demo-api:api"]["runs"] = 3
        added = L.merge_areas(self.ledger, "demo-api", ["api", "auth"])
        self.assertEqual(added, 1)
        self.assertIn("demo-api:db", self.ledger["areas"])
        self.assertEqual(self.ledger["areas"]["demo-api:api"]["runs"], 3)

    def test_deleted_derived_area_is_not_readded(self):
        L.merge_areas(self.ledger, "demo-api", ["api", "db"])
        del self.ledger["areas"]["demo-api:db"]
        added = L.merge_areas(self.ledger, "demo-api", ["api", "db"])
        self.assertEqual(added, 0)
        self.assertNotIn("demo-api:db", self.ledger["areas"])
        self.assertEqual(self.ledger["repos"]["demo-api"]["derived"], ["api", "db"])

    def test_new_directory_still_added_after_deletion(self):
        L.merge_areas(self.ledger, "demo-api", ["api", "db"])
        del self.ledger["areas"]["demo-api:db"]
        added = L.merge_areas(self.ledger, "demo-api", ["api", "db", "jobs"])
        self.assertEqual(added, 1)
        self.assertIn("demo-api:jobs", self.ledger["areas"])
        self.assertNotIn("demo-api:db", self.ledger["areas"])

    def test_legacy_ledger_without_derived_treats_current_areas_as_derived(self):
        self.ledger["areas"]["demo-api:api"] = {"last_hunted": None, "runs": 0, "confirmed": 0, "rejected": 0}
        added = L.merge_areas(self.ledger, "demo-api", ["api", "db"])
        self.assertEqual(added, 1)
        self.assertEqual(self.ledger["repos"]["demo-api"]["derived"], ["api", "db"])

    def test_select_prefers_never_hunted_then_churn(self):
        L.merge_areas(self.ledger, "demo-api", ["api", "db", "auth"])
        L.record_area(self.ledger, "demo-api:api", date(2026, 10, 1), 0, 1)
        churn = {"demo-api:auth": 10}
        picked = L.select(self.ledger, 2, TODAY, churn)
        self.assertEqual(picked, ["demo-api:auth", "demo-api:db"])

    def test_select_zero_churn_first_run(self):
        L.merge_areas(self.ledger, "demo-ui", ["src"])
        L.merge_areas(self.ledger, "demo-flow", ["core"])  # not in repos map: never selected
        self.assertEqual(L.select(self.ledger, 3, TODAY, {}), ["demo-ui:src"])

    def test_focus_tokens_all_must_match(self):
        L.merge_areas(self.ledger, "demo-api", ["api/auth", "api/runs"])
        L.merge_areas(self.ledger, "demo-engine", ["backend/auth"])
        self.assertEqual(L.select(self.ledger, 5, TODAY, {}, focus="api auth"), ["demo-api:api/auth"])

    def test_focus_matching_nothing_returns_empty(self):
        L.merge_areas(self.ledger, "demo-api", ["api"])
        self.assertEqual(L.select(self.ledger, 5, TODAY, {}, focus="enigne"), [])

    def test_exclude_and_repo_restriction(self):
        L.merge_areas(self.ledger, "demo-api", ["a", "b"])
        L.merge_areas(self.ledger, "demo-ui", ["c"])
        picked = L.select(self.ledger, 5, TODAY, {}, exclude=["demo-api:a"], repos=["demo-api"])
        self.assertEqual(picked, ["demo-api:b"])


class Churn(unittest.TestCase):
    def test_counts_commits_not_files(self):
        log = "@@commit\n\napi/a.py\napi/b.py\n@@commit\n\ndb/x.py\napi/c.py\n@@commit\n\nREADME.md\n"
        self.assertEqual(L.count_churn(log, ["api", "db"]), {"api": 2, "db": 1})


class Findings(unittest.TestCase):
    def test_fingerprint_normalizes_summary(self):
        a = L.fingerprint("r", "f.py", "Null deref in parse()!")
        b = L.fingerprint("r", "f.py", "null  deref in PARSE")
        self.assertEqual(a, b)
        self.assertNotEqual(a, L.fingerprint("r", "g.py", "null deref in parse"))

    def test_record_finding_and_roundtrip(self):
        led = L.load("/nonexistent")
        fp = L.fingerprint("demo-api", "a.py", "x")
        L.record_finding(led, fp, "rejected", TODAY, "demo-api", "a.py", "x")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "coverage.json")
            L.save(path, led)
            again = L.load(path)
        self.assertEqual(again["findings"][fp]["status"], "rejected")
        self.assertEqual(again["findings"][fp]["date"], "2026-10-15")

    def test_record_finding_stores_repro_and_report(self):
        led = L.load("/nonexistent")
        L.record_finding(led, "aa", "pending", TODAY, "r", "a.py", "x",
                         repro="repros/2026-10-15/th-3", report="../Test Hunt/2026-10-15.md")
        self.assertEqual(led["findings"]["aa"]["repro"], "repros/2026-10-15/th-3")
        self.assertEqual(led["findings"]["aa"]["report"], "../Test Hunt/2026-10-15.md")

    def test_record_finding_omits_unset_repro_and_report(self):
        led = L.load("/nonexistent")
        L.record_finding(led, "aa", "pending", TODAY, "r", "a.py", "x")
        self.assertNotIn("repro", led["findings"]["aa"])
        self.assertNotIn("report", led["findings"]["aa"])

    def test_rerecording_keeps_earlier_repro_and_report(self):
        led = L.load("/nonexistent")
        L.record_finding(led, "aa", "pending", date(2026, 10, 1), "r", "a.py", "x",
                         repro="repros/2026-10-01/2", report="2026-10-01.md")
        L.record_finding(led, "aa", "filed", TODAY, "r", "a.py", "x", issue="https://gh/1")
        entry = led["findings"]["aa"]
        self.assertEqual(entry["status"], "filed")
        self.assertEqual(entry["issue"], "https://gh/1")
        self.assertEqual(entry["repro"], "repros/2026-10-01/2")
        self.assertEqual(entry["report"], "2026-10-01.md")

    def test_pending_lists_only_pending_oldest_first(self):
        led = L.load("/nonexistent")
        L.record_finding(led, "bb", "pending", TODAY, "demo-api", "b.py", "b")
        L.record_finding(led, "aa", "pending", date(2026, 10, 1), "demo-engine", "a.py", "a",
                         repro="repros/2026-10-01/th-1")
        L.record_finding(led, "cc", "filed", TODAY, "demo-api", "c.py", "c", issue="u")
        L.record_finding(led, "dd", "rejected", TODAY, "demo-api", "d.py", "d")
        got = L.pending(led)
        self.assertEqual([f["fp"] for f in got], ["aa", "bb"])
        self.assertEqual(got[0]["repro"], "repros/2026-10-01/th-1")
        self.assertEqual(got[0]["repo"], "demo-engine")

    def test_pending_repo_and_exclude_filters(self):
        led = L.load("/nonexistent")
        L.record_finding(led, "aa", "pending", TODAY, "demo-api", "a.py", "a")
        L.record_finding(led, "bb", "pending", TODAY, "demo-api", "b.py", "b")
        L.record_finding(led, "cc", "pending", TODAY, "demo-ui", "c.py", "c")
        self.assertEqual([f["fp"] for f in L.pending(led, repo="demo-api")], ["aa", "bb"])
        self.assertEqual([f["fp"] for f in L.pending(led, exclude=["aa", "cc"])], ["bb"])

    def test_legacy_findings_without_new_fields_still_listed(self):
        led = L.load("/nonexistent")
        led["findings"]["aa"] = {"status": "pending", "date": "2026-10-01", "repo": "r", "file": "a.py",
                                 "summary": "x"}
        self.assertEqual(L.pending(led), [{"fp": "aa", "status": "pending", "date": "2026-10-01", "repo": "r",
                                           "file": "a.py", "summary": "x"}])


class SelectCli(unittest.TestCase):
    def test_select_runs_real_git_log_and_finds_areas(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "ledger.py")
        git_env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "wt", "demo-api")
            os.makedirs(os.path.join(repo, "api"))
            os.makedirs(os.path.join(repo, "db"))
            ledger_path = os.path.join(tmp, "coverage.json")
            subprocess.run(["git", "init", "-q", repo], check=True)
            for rel, body in (("api/a.py", "1\n"), ("db/x.py", "1\n")):
                with open(os.path.join(repo, rel), "w") as f:
                    f.write(body)
            subprocess.run(["git", "-C", repo, "add", "."], check=True)
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "-m", "one"], check=True, env=git_env)
            with open(os.path.join(repo, "api/a.py"), "a") as f:
                f.write("2\n")
            subprocess.run(["git", "-C", repo, "add", "."], check=True)
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "-m", "two"], check=True, env=git_env)

            def run(*args):
                env = dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(tmp))
                return subprocess.run([sys.executable, script, "--ledger", ledger_path] + list(args),
                                      check=True, capture_output=True, text=True, env=env).stdout

            run("init")
            run("derive", "--repo", "demo-api", "--worktree", repo)
            out = run("select", "--n", "2", "--worktrees", os.path.join(tmp, "wt"))
            picked = json.loads(out)
            self.assertIn("demo-api:api", picked)
            self.assertIn("demo-api:db", picked)


class FindingsCli(unittest.TestCase):
    def test_record_finding_with_repro_then_pending(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "ledger.py")
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = os.path.join(tmp, "coverage.json")

            def run(*args):
                env = dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(tmp))
                return subprocess.run([sys.executable, script, "--ledger", ledger_path] + list(args),
                                      check=True, capture_output=True, text=True, env=env).stdout

            run("init")
            run("record-finding", "--fp", "aa", "--status", "pending", "--repo", "demo-api",
                "--file", "a.py", "--summary", "x", "--repro", "repros/2026-10-15/th-1",
                "--report", "../Test Hunt/2026-10-15.md")
            run("record-finding", "--fp", "bb", "--status", "pending", "--repo", "demo-ui",
                "--file", "b.ts", "--summary", "y")
            run("record-finding", "--fp", "cc", "--status", "declined", "--repo", "demo-api",
                "--file", "c.py", "--summary", "z")
            got = json.loads(run("pending"))
            self.assertEqual([f["fp"] for f in got], ["aa", "bb"])
            self.assertEqual(got[0]["repro"], "repros/2026-10-15/th-1")
            self.assertEqual(got[0]["report"], "../Test Hunt/2026-10-15.md")
            self.assertEqual([f["fp"] for f in json.loads(run("pending", "--exclude", "aa"))], ["bb"])
            self.assertEqual([f["fp"] for f in json.loads(run("pending", "--repo", "demo-api"))], ["aa"])


if __name__ == "__main__":
    unittest.main()
