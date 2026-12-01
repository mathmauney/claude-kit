import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import fixledger as F  # noqa: E402

NOW = datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)


class Record(unittest.TestCase):
    def test_record_and_roundtrip(self):
        led = F.load("/nonexistent/ledger.json")
        self.assertEqual(led, {})
        F.record(led, "demo-api#765", "fixed", NOW, branch="bugfix/765-x")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub dir", "ledger.json")
            F.save(path, led)
            again = F.load(path)
        e = again["demo-api#765"]
        self.assertEqual(e["status"], "fixed")
        self.assertEqual(e["attempted_at"], "2026-10-15T18:00:00Z")
        self.assertEqual(e["branch"], "bugfix/765-x")

    def test_unknown_status_rejected(self):
        with self.assertRaises(ValueError):
            F.record({}, "k#1", "merged", NOW)

    def test_skip_and_drop_need_reason(self):
        for status in ("skipped", "dropped"):
            with self.assertRaises(ValueError):
                F.record({}, "k#1", status, NOW)
            led = {}
            F.record(led, "k#1", status, NOW, reason="too big")
            self.assertEqual(led["k#1"]["reason"], "too big")

    def test_save_relative_path(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                F.save("ledger.json", {"a#1": {"status": "fixed"}})
                self.assertTrue(os.path.exists(os.path.join(d, "ledger.json")))
            finally:
                os.chdir(cwd)


class ShouldAttempt(unittest.TestCase):
    def test_unknown_issue_is_attempted(self):
        self.assertTrue(F.should_attempt({}, "a#1", "2026-10-15T10:00:00Z"))

    def test_not_retried_unless_issue_updated_after_attempt(self):
        led = {}
        F.record(led, "a#1", "dropped", NOW, reason="tests failed")
        self.assertFalse(F.should_attempt(led, "a#1", "2026-10-15T17:59:59Z"))
        self.assertFalse(F.should_attempt(led, "a#1", "2026-10-15T18:00:00Z"))
        self.assertTrue(F.should_attempt(led, "a#1", "2026-10-15T18:00:01Z"))

    def test_pr_opened_never_retried(self):
        led = {}
        F.record(led, "a#1", "pr-opened", NOW, pr="https://example.test/pr/1")
        self.assertFalse(F.should_attempt(led, "a#1", "2030-01-01T00:00:00Z"))


if __name__ == "__main__":
    unittest.main()
