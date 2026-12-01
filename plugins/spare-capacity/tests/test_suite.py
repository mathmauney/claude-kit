import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import suite as S  # noqa: E402

HEAD = '<?xml version="1.0"?><testsuites><testsuite name="pytest">'
TAIL = "</testsuite></testsuites>"


def case(file, cls, name, outcome=None):
    inner = {"fail": "<failure message='x'/>", "error": "<error message='x'/>", "skip": "<skipped/>"}.get(outcome, "")
    file_attr = ' file="%s"' % file if file is not None else ""
    return '<testcase classname="%s" name="%s"%s>%s</testcase>' % (cls, name, file_attr, inner)


class Suite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def xml(self, name, *cases):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(HEAD + "".join(cases) + TAIL)
        return path

    def test_clean_addition_drops_nothing(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1"),
                                case("api/test_new.py", "api.test_new", "test_n")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(r["drop"], [])
        self.assertEqual(r["new_failures_elsewhere"], [])

    def test_failing_added_test_is_dropped(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1"),
                                case("api/test_new.py", "api.test_new", "test_n", "fail")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(r["drop"], ["src/api/test_new.py"])
        self.assertEqual(len(r["new_failures_in_added"]), 1)

    def test_added_test_that_never_ran_is_dropped(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(r["not_run"], ["src/api/test_new.py"])
        self.assertEqual(r["drop"], ["src/api/test_new.py"])

    def test_collection_error_in_added_file_is_dropped(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1"),
                                case(None, "", "api.test_new", "error")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(r["drop"], ["src/api/test_new.py"])

    def test_real_pytest_collection_error_shape(self):
        # Shape captured from pytest 9.1.1 with -o junit_family=xunit1: file attr set, classname empty.
        after = S.load(self.xml("a.xml", case("pkg/test_broken.py", "", "pkg.test_broken", "error")))
        self.assertEqual(after, {"pkg/test_broken.py::::pkg.test_broken": ("pkg/test_broken.py", True)})

    def test_preexisting_failures_do_not_count(self):
        before = S.load(self.xml("b.xml", case("api/test_db.py", "api.test_db", "test_1", "error")))
        after = S.load(self.xml("a.xml", case("api/test_db.py", "api.test_db", "test_1", "error"),
                                case("api/test_new.py", "api.test_new", "test_n")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(r["drop"], [])
        self.assertEqual(r["new_failures_elsewhere"], [])
        self.assertEqual(r["preexisting_failures"], 1)

    def test_breaking_another_test_is_reported(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1", "fail"),
                                case("api/test_new.py", "api.test_new", "test_n")))
        r = S.compare(before, after, ["src/api/test_new.py"])
        self.assertEqual(len(r["new_failures_elsewhere"]), 1)
        self.assertEqual(r["drop"], [])

    def test_suffix_match_respects_path_boundaries(self):
        before = S.load(self.xml("b.xml", case("x/test_a.py", "x.test_a", "t")))
        after = S.load(self.xml("a.xml", case("x/test_a.py", "x.test_a", "t"),
                                case("st_new.py", "st_new", "t", "fail")))
        r = S.compare(before, after, ["backend/tests/test_new.py"])
        self.assertEqual(r["not_run"], ["backend/tests/test_new.py"])
        self.assertEqual(len(r["new_failures_elsewhere"]), 1)

    def test_skipped_is_not_failure(self):
        after = S.load(self.xml("a.xml", case("t/test_s.py", "t.test_s", "t", "skip")))
        self.assertFalse(list(after.values())[0][1])

    def test_load_rejects_unusable_reports(self):
        missing = os.path.join(self.dir, "missing.xml")
        bad = os.path.join(self.dir, "bad.xml")
        with open(bad, "w") as f:
            f.write("<testsuites><testsuite>")
        empty = self.xml("empty.xml")
        xunit2 = self.xml("x2.xml", case(None, "api.test_a", "test_1"))
        for path in (missing, bad, empty, xunit2):
            with self.subTest(path=path), self.assertRaises(ValueError):
                S.load(path)

    def test_cli_exits_2_on_unusable_report(self):
        before = self.xml("b.xml", case("t/test_a.py", "t.test_a", "t"))
        added = os.path.join(self.dir, "added.txt")
        with open(added, "w") as f:
            f.write("t/test_new.py\n")
        proc = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "suite.py"),
                               "--before", before, "--after", os.path.join(self.dir, "nope.xml"),
                               "--added-file", added], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stdout))


    def test_unrun_added_file_not_hidden_by_suffix_match(self):
        # backend/tests/test_utils.py is added but never collected; a pre-existing file with the
        # same basename must not count as the added test having run.
        before = S.load(self.xml("b.xml", case("test_utils.py", "test_utils", "test_old")))
        after = S.load(self.xml("a.xml", case("test_utils.py", "test_utils", "test_old")))
        r = S.compare(before, after, ["backend/tests/test_utils.py"])
        self.assertEqual(r["not_run"], ["backend/tests/test_utils.py"])
        self.assertEqual(r["drop"], ["backend/tests/test_utils.py"])

    def test_failure_in_preexisting_file_not_attributed_to_added_path(self):
        before = S.load(self.xml("b.xml", case("tests/test_utils.py", "tests.test_utils", "test_old")))
        after = S.load(self.xml("a.xml", case("tests/test_utils.py", "tests.test_utils", "test_old"),
                                case("tests/test_utils.py", "tests.test_utils", "test_new", "fail")))
        r = S.compare(before, after, ["backend/tests/test_utils.py"])
        self.assertEqual(r["new_failures_in_added"], [])
        self.assertEqual(len(r["new_failures_elsewhere"]), 1)
        self.assertEqual(r["drop"], ["backend/tests/test_utils.py"])

    def test_missing_after_lists_vanished_tests(self):
        before = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1"),
                                 case("api/test_a.py", "api.test_a", "test_2")))
        after = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1")))
        r = S.compare(before, after, [])
        self.assertEqual(r["missing_after"], ["api/test_a.py::api.test_a::test_2"])
        self.assertEqual(r["drop"], [])
        self.assertEqual(S.compare(before, before, [])["missing_after"], [])

    def test_duplicate_ids_keep_failure(self):
        tid = "api/test_a.py::api.test_a::test_1"
        passing_then_failing = S.load(self.xml("a.xml", case("api/test_a.py", "api.test_a", "test_1"),
                                               case("api/test_a.py", "api.test_a", "test_1", "fail")))
        failing_then_passing = S.load(self.xml("b.xml", case("api/test_a.py", "api.test_a", "test_1", "fail"),
                                               case("api/test_a.py", "api.test_a", "test_1")))
        self.assertTrue(passing_then_failing[tid][1])
        self.assertTrue(failing_then_passing[tid][1])


if __name__ == "__main__":
    unittest.main()
