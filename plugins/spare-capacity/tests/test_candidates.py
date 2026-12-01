import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import candidates as C  # noqa: E402
import fixledger as F  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

C.configure({n: "acme/" + n for n in helpers.DEMO}, {a: n for n, a in helpers.DEMO.items()})


def issue(repo, n, labels=(), assignees=(), linked=(), state="OPEN", created="2026-10-01T00:00:00Z",
          updated="2026-10-15T00:00:00Z"):
    return {"repo": repo, "number": n, "title": "t%d" % n, "url": "https://x/%d" % n, "state": state,
            "labels": [{"name": l} for l in labels], "assignees": [{"login": a} for a in assignees],
            "closedByPullRequestsReferences": [{"number": p} for p in linked],
            "createdAt": created, "updatedAt": updated}


class Refs(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(C.normalize_ref("api#765"), "demo-api#765")
        self.assertEqual(C.normalize_ref("demo-engine#3"), "demo-engine#3")
        with self.assertRaises(ValueError):
            C.normalize_ref("765")

    def test_hunt_filed_keys(self):
        led = {"findings": {
            "a": {"status": "filed", "issue": "https://github.com/acme/demo-api/issues/762"},
            "b": {"status": "pending"},
            "c": {"status": "declined"}}}
        self.assertEqual(C.hunt_filed_keys(led), {"demo-api#762"})

    def test_extract_refs_body_url_and_branch(self):
        refs = C.extract_refs("demo-api", "Fixes #12 and see https://github.com/acme/demo-ui/issues/5",
                              "759-a-launch-officer-can-cancel")
        self.assertEqual(refs, {"demo-api#12", "demo-ui#5", "demo-api#759"})
        self.assertEqual(C.extract_refs("demo-api", "", "bugfix/765-x"), {"demo-api#765"})
        self.assertEqual(C.extract_refs("demo-api", None, "feature-branch"), set())

    def test_extract_refs_cross_repo_short(self):
        refs = C.extract_refs("demo-ui", "Needs acme/demo-api#765 and demo-engine#9, also #3", "")
        self.assertEqual(refs, {"demo-api#765", "demo-engine#9", "demo-ui#3"})


class Select(unittest.TestCase):
    def test_filters_and_reasons(self):
        issues = [
            issue("demo-api", 1, labels=["auto-fix"]),
            issue("demo-api", 2, labels=["auto-fix"], assignees=["someone"]),
            issue("demo-api", 3, labels=["auto-fix"], linked=[50]),
            issue("demo-api", 4, labels=["auto-fix"]),
            issue("demo-api", 5, labels=["auto-fix"], state="CLOSED"),
            issue("demo-api", 6, labels=["auto-fix"]),
            issue("demo-api", 7),
        ]
        led = {}
        F.record(led, "demo-api#6", "dropped", datetime(2026, 10, 15, 12, tzinfo=timezone.utc), reason="x")
        cands, excl = C.select(issues, set(), led, {"demo-api#4"})
        self.assertEqual([c["key"] for c in cands], ["demo-api#1"])
        reasons = {e["key"]: e["reason"] for e in excl}
        self.assertEqual(reasons["demo-api#2"], "assigned")
        self.assertEqual(reasons["demo-api#3"], "linked PR")
        self.assertEqual(reasons["demo-api#4"], "open PR references it")
        self.assertEqual(reasons["demo-api#5"], "not open")
        self.assertEqual(reasons["demo-api#6"], "already attempted")
        self.assertEqual(reasons["demo-api#7"], "not opted in")

    def test_ranking_hunt_first_then_oldest(self):
        issues = [
            issue("demo-ui", 9, labels=["auto-fix"], created="2026-01-01T00:00:00Z"),
            issue("demo-api", 8, labels=["auto-fix"], created="2026-02-01T00:00:00Z"),
            issue("demo-api", 765, created="2026-10-15T00:00:00Z"),
        ]
        cands, _ = C.select(issues, {"demo-api#765"}, {}, set())
        self.assertEqual([c["key"] for c in cands], ["demo-api#765", "demo-ui#9", "demo-api#8"])
        self.assertEqual(cands[0]["source"], "bug-hunt")

    def test_only_restricts_but_rules_still_apply(self):
        issues = [issue("demo-api", 1, labels=["auto-fix"]),
                  issue("demo-api", 2, labels=["auto-fix"], assignees=["x"]),
                  issue("demo-api", 3, labels=["auto-fix"])]
        cands, excl = C.select(issues, set(), {}, set(), only=["api#1", "api#2"])
        self.assertEqual([c["key"] for c in cands], ["demo-api#1"])
        self.assertIn({"key": "demo-api#2", "reason": "assigned"}, excl)
        self.assertNotIn("demo-api#3", [e["key"] for e in excl])


    def test_requested_waives_opt_in_only(self):
        issues = [issue("demo-api", 1), issue("demo-api", 2, assignees=["x"])]
        cands, excl = C.select(issues, set(), {}, set(), only=["api#1", "api#2", "api#3"])
        self.assertEqual([(c["key"], c["source"]) for c in cands], [("demo-api#1", "requested")])
        reasons = {e["key"]: e["reason"] for e in excl}
        self.assertEqual(reasons["demo-api#2"], "assigned")
        self.assertEqual(reasons["demo-api#3"], "not found")


class OnlyMain(unittest.TestCase):
    def _run(self, only):
        import contextlib
        import io
        import json
        import tempfile
        from unittest import mock

        def fake_gh(args):
            if args[:2] == ["label", "list"]:
                return [{"name": "auto-fix"}]
            if args[:2] == ["issue", "list"]:
                return []
            if args[:2] == ["pr", "list"]:
                return []
            if args[:2] == ["issue", "view"]:
                if args[2] == "404":
                    raise RuntimeError("not found")
                return {"number": int(args[2]), "title": "t", "url": "u", "state": "OPEN", "labels": [],
                        "assignees": [], "closedByPullRequestsReferences": [],
                        "createdAt": "2026-10-01T00:00:00Z", "updatedAt": "2026-10-15T00:00:00Z"}
            raise AssertionError(args)

        with tempfile.TemporaryDirectory() as d:
            argv = ["candidates.py", "--fix-ledger", os.path.join(d, "l.json"),
                    "--hunt-ledger", os.path.join(d, "h.json"), "--only"] + only
            buf = io.StringIO()
            with mock.patch.object(C, "_gh", side_effect=fake_gh), mock.patch.object(sys, "argv", argv), \
                    mock.patch.dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(d)), \
                    contextlib.redirect_stdout(buf):
                C.main()
        return json.loads(buf.getvalue())

    def test_requested_unlabelled_fetched_and_missing_reported(self):
        out = self._run(["api#7", "api#404"])
        self.assertEqual([(c["key"], c["source"]) for c in out["candidates"]], [("demo-api#7", "requested")])
        self.assertIn({"key": "demo-api#404", "reason": "not found"}, out["excluded"])

    def test_invalid_ref_exits_2(self):
        import contextlib
        import io
        from unittest import mock
        err = io.StringIO()
        import tempfile
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sys, "argv", ["candidates.py", "--only", "765"]), \
                mock.patch.dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(d)), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            C.main()
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("issue ref", err.getvalue())


class FailClosed(unittest.TestCase):
    def test_pr_list_failure_drops_whole_repo(self):
        import contextlib
        import io
        import json
        import tempfile
        from unittest import mock

        def fake_gh(args):
            repo = args[args.index("--repo") + 1].split("/")[1] if "--repo" in args else None
            if args[:2] == ["label", "list"]:
                return [{"name": "auto-fix"}]
            if args[:2] == ["issue", "list"]:
                return [{"number": 1, "title": "t", "url": "u", "state": "OPEN", "labels": [{"name": "auto-fix"}],
                         "assignees": [], "closedByPullRequestsReferences": [], "createdAt": "2026-10-01T00:00:00Z",
                         "updatedAt": "2026-10-15T00:00:00Z"}]
            if args[:2] == ["issue", "view"]:
                return {"number": int(args[2]), "title": "hunt", "url": "u", "state": "OPEN", "labels": [],
                        "assignees": [], "closedByPullRequestsReferences": [], "createdAt": "2026-10-01T00:00:00Z",
                        "updatedAt": "2026-10-15T00:00:00Z"}
            if args[:2] == ["pr", "list"]:
                if repo == "demo-api":
                    raise RuntimeError("simulated pr list failure")
                return []
            raise AssertionError("unexpected gh call %r" % (args,))

        with tempfile.TemporaryDirectory() as d:
            hunt_path = os.path.join(d, "hunt.json")
            with open(hunt_path, "w") as f:
                json.dump({"findings": {"a": {"status": "filed", "issue":
                           "https://github.com/acme/demo-api/issues/800"}}}, f)
            fix_path = os.path.join(d, "fix-ledger.json")  # does not exist: empty ledger
            argv = ["candidates.py", "--fix-ledger", fix_path, "--hunt-ledger", hunt_path]
            buf = io.StringIO()
            with mock.patch.object(C, "_gh", side_effect=fake_gh), mock.patch.object(sys, "argv", argv), \
                    mock.patch.dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(d)), \
                    contextlib.redirect_stdout(buf):
                C.main()
        out = json.loads(buf.getvalue())
        self.assertIn("demo-api", out["errors"])
        self.assertIn("simulated pr list failure", out["errors"]["demo-api"])
        cand_keys = [c["key"] for c in out["candidates"]]
        self.assertFalse([k for k in cand_keys if k.startswith("demo-api#")])
        self.assertIn("demo-ui#1", cand_keys)
        self.assertIn("demo-engine#1", cand_keys)
        self.assertNotIn("demo-api", out["label_missing"])


class BodyMarker(unittest.TestCase):
    def test_body_marked_issue_is_bug_hunt_candidate(self):
        import contextlib
        import io
        import json
        import tempfile
        from unittest import mock

        def issue(n, body):
            return {"number": n, "title": "t", "url": "u", "state": "OPEN", "labels": [], "assignees": [],
                    "closedByPullRequestsReferences": [], "createdAt": "2026-10-01T00:00:00Z",
                    "updatedAt": "2026-10-15T00:00:00Z", "body": body}

        def fake_gh(args):
            if args[:2] == ["label", "list"]:
                return [{"name": "auto-fix"}]
            if args[:2] == ["issue", "list"] and "--search" in args:
                return [issue(5, "Evidence...\nFound by an automated bug hunt; verifier verdict: CONFIRMED."),
                        issue(6, "an automated tool found this, sort of")]
            if args[:2] in (["issue", "list"], ["pr", "list"]):
                return []
            raise AssertionError(args)

        with tempfile.TemporaryDirectory() as d:
            argv = ["candidates.py", "--fix-ledger", os.path.join(d, "l.json"),
                    "--hunt-ledger", os.path.join(d, "h.json")]
            buf = io.StringIO()
            with mock.patch.object(C, "_gh", side_effect=fake_gh), mock.patch.object(sys, "argv", argv), \
                    mock.patch.dict(os.environ, SPARE_CAPACITY_CONFIG=helpers.write_config(d)), \
                    contextlib.redirect_stdout(buf):
                C.main()
        out = json.loads(buf.getvalue())
        api = [(c["key"], c["source"]) for c in out["candidates"] if c["repo"] == "demo-api"]
        self.assertEqual(api, [("demo-api#5", "bug-hunt")])
        self.assertNotIn("demo-api#6", [c["key"] for c in out["candidates"]])
        self.assertNotIn("body", out["candidates"][0])


class NeedsDecision(unittest.TestCase):
    def test_needs_decision_label_excludes_even_when_requested(self):
        it = {"repo": "demo-api", "number": 9, "title": "t", "url": "u", "state": "OPEN",
              "labels": [{"name": "auto-fix"}, {"name": "needs-decision"}], "assignees": [],
              "closedByPullRequestsReferences": [], "createdAt": "2026-10-01T00:00:00Z",
              "updatedAt": "2026-10-15T00:00:00Z"}
        for only in (None, ["api#9"]):
            cands, excl = C.select([it], set(), {}, set(), only)
            self.assertEqual(cands, [])
            self.assertEqual(excl, [{"key": "demo-api#9", "reason": "needs decision"}])


class GenericRefs(unittest.TestCase):
    def test_unknown_repos_are_ignored_and_owner_slug_maps(self):
        refs = C.extract_refs("demo-api", "see other/thing#4, acme/demo-ui#5 and https://github.com/other/x/issues/9", "")
        self.assertEqual(refs, {"demo-ui#5"})

    def test_normalize_accepts_owner_slug_and_rejects_unknown(self):
        self.assertEqual(C.normalize_ref("acme/demo-engine#3"), "demo-engine#3")
        with self.assertRaises(ValueError):
            C.normalize_ref("nope#3")


if __name__ == "__main__":
    unittest.main()
