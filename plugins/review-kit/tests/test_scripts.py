import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, SCRIPTS)
import review_hint  # noqa: E402

FAKE_GH = """#!/bin/sh
echo "$@" >> "$FAKE_GH_LOG"
[ -f "$FAKE_GH_OUT" ] && cat "$FAKE_GH_OUT"
exit "${FAKE_GH_RC:-0}"
"""


class FakeGh(unittest.TestCase):
    """Runs the watcher scripts with a stub `gh` first on PATH that prints a canned answer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        bin_dir = os.path.join(self.dir, "bin")
        os.makedirs(bin_dir)
        gh = os.path.join(bin_dir, "gh")
        with open(gh, "w") as f:
            f.write(FAKE_GH)
        os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
        self.state = os.path.join(self.dir, "state")
        self.log = os.path.join(self.dir, "gh.log")
        self.out = os.path.join(self.dir, "gh.out")
        self.env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"], FAKE_GH_LOG=self.log,
                        FAKE_GH_OUT=self.out, REVIEW_KIT_STATE=self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def gh_says(self, text, rc=0):
        with open(self.out, "w") as f:
            f.write(text)
        self.env["FAKE_GH_RC"] = str(rc)

    def run_script(self, name, *args, timeout=10):
        return subprocess.run(["bash", os.path.join(SCRIPTS, name)] + list(args), env=self.env,
                              capture_output=True, text=True, timeout=timeout)

    def gh_calls(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log) as f:
            return len(f.read().splitlines())

    def state_file(self, name, lines=None):
        path = os.path.join(self.state, name)
        if lines is not None:
            os.makedirs(self.state, exist_ok=True)
            with open(path, "w") as f:
                f.write("".join(l + "\n" for l in lines))
        return path


class WatchPr(FakeGh):
    def test_push_is_reported(self):
        self.gh_says("OPEN\nnew-sha\n")
        p = self.run_script("watch-pr.sh", "acme/web", "12", "old-sha", "1")
        self.assertEqual((p.returncode, p.stdout), (0, "PUSHED new-sha\n"))

    def test_merge_is_reported(self):
        self.gh_says("MERGED\nold-sha\n")
        p = self.run_script("watch-pr.sh", "acme/web", "12", "old-sha", "1")
        self.assertEqual(p.stdout, "MERGED old-sha\n")

    def test_failed_gh_is_retried_not_reported(self):
        self.gh_says("", rc=1)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_script("watch-pr.sh", "acme/web", "12", "old-sha", "1", timeout=2.5)
        self.assertGreaterEqual(self.gh_calls(), 2)

    def test_missing_args(self):
        self.assertEqual(self.run_script("watch-pr.sh", "acme/web").returncode, 2)


ALWAYS = ["1", "--hours", "0-24", "--days", "1-7"]
A, B = "https://github.com/acme/web/pull/1", "https://github.com/acme/api/pull/2"


class WatchReviewQueue(FakeGh):
    def test_new_pr_wakes_and_is_kept_in_pending(self):
        self.state_file("seen.txt", [A])
        self.gh_says("%s\tFix login\n%s\tAdd cache\n" % (A, B))
        p = self.run_script("watch-review-queue.sh", *ALWAYS)
        self.assertEqual((p.returncode, p.stdout), (0, "NEW %s\tAdd cache\n" % B))
        with open(self.state_file("pending.txt")) as f:
            self.assertEqual(f.read(), "NEW %s\tAdd cache\n" % B)
        with open(self.state_file("seen.txt")) as f:
            self.assertEqual(f.read().split(), sorted([A, B]))
        self.assertFalse(os.path.exists(self.state_file("watcher.pid")))

    def test_first_poll_only_seeds(self):
        self.gh_says("%s\tFix login\n" % A)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_script("watch-review-queue.sh", *ALWAYS, timeout=2.5)
        with open(self.state_file("seen.txt")) as f:
            self.assertEqual(f.read().split(), [A])

    def test_dispatched_pr_never_wakes(self):
        self.state_file("seen.txt", [A])
        self.state_file("dispatched.txt", [B])
        self.gh_says("%s\tFix login\n%s\tAdd cache\n" % (A, B))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_script("watch-review-queue.sh", *ALWAYS, timeout=2.5)
        self.assertFalse(os.path.exists(self.state_file("pending.txt")))

    def test_outside_hours_never_polls(self):
        hour = datetime.now(timezone.utc).hour
        later = "%d-%d" % (hour + 1, hour + 2)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_script("watch-review-queue.sh", "1", "--tz", "UTC", "--hours", later, "--days", "1-7",
                            timeout=2.5)
        self.assertEqual(self.gh_calls(), 0)

    def test_second_watcher_steps_aside(self):
        self.state_file("watcher.pid", [str(os.getpid())])
        p = self.run_script("watch-review-queue.sh", *ALWAYS)
        self.assertEqual(p.stdout, "ALREADY_RUNNING %d\n" % os.getpid())

    def test_bad_args(self):
        for args in (["--hours", "eight"], ["--days", "0-9"], ["--tz"], ["soon"]):
            self.assertEqual(self.run_script("watch-review-queue.sh", *args).returncode, 2, args)


class ReviewHint(unittest.TestCase):
    def test_matches_only_code_review_commands(self):
        self.assertIsNotNone(review_hint.hint_for("/code-review 12"))
        self.assertIsNotNone(review_hint.hint_for("  /code-review"))
        self.assertIsNone(review_hint.hint_for("/code-reviewer 12"))
        self.assertIsNone(review_hint.hint_for("please /code-review 12"))
        self.assertIsNone(review_hint.hint_for(None))

    def test_hook_output(self):
        run = lambda payload: subprocess.run([sys.executable, os.path.join(SCRIPTS, "review_hint.py")],
                                             input=payload, capture_output=True, text=True).stdout
        out = json.loads(run(json.dumps({"prompt": "/code-review 7 high"})))
        self.assertIn("review-kit:pr-review", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(run(json.dumps({"prompt": "hello"})), "")
        self.assertEqual(run("not json"), "")


if __name__ == "__main__":
    unittest.main()
