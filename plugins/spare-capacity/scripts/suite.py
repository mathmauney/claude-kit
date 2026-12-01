#!/usr/bin/env python3
"""Compare JUnit XML results before and after adding tests, for /test-hunt draft PRs.

Run suites with `-o junit_family=xunit1` so every test case carries a `file` attribute, and
with `--continue-on-collection-errors` so one broken file does not interrupt the rest of the run
(an interrupted run shows up as a non-empty `missing_after`).
"""
import argparse
import json
import sys
import xml.etree.ElementTree as ET


def load(path):
    """Map each test id to (file, failed). Raises ValueError if the report can't be trusted."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as e:
        raise ValueError("unreadable junit report %s: %s" % (path, e))
    cases = {}
    for tc in root.iter("testcase"):
        cls, name, file = tc.get("classname", ""), tc.get("name", ""), tc.get("file")
        if not file:
            if cls:
                raise ValueError("testcase %s::%s has no file attribute in %s; run pytest with "
                                 "-o junit_family=xunit1" % (cls, name, path))
            # pytest names a collection error by dotted module path, e.g. "api.test_new"
            file = name if name.endswith(".py") or "/" in name else name.replace(".", "/") + ".py"
        failed = tc.find("failure") is not None or tc.find("error") is not None
        tid = "%s::%s::%s" % (file, cls, name)
        failed = failed or cases.get(tid, (None, False))[1]  # a repeated id keeps any failure
        cases[tid] = (file, failed)
    if not cases:
        raise ValueError("no test cases in %s" % path)
    return cases


def _matches(file, added):
    file = file.replace("\\", "/")
    if file.startswith("./"):
        file = file[2:]
    return added == file or added.endswith("/" + file)


def compare(before, after, added):
    # Added files are brand new, so only cases from files absent from `before` can be them.
    # A pre-existing file with the same basename must not hide an added test that never ran.
    before_files = {f for f, _ in before.values()}
    in_added, elsewhere = [], []
    for tid in sorted(after):
        file, failed = after[tid]
        if not failed or before.get(tid, (None, False))[1]:
            continue
        new_file = file not in before_files
        if new_file and any(_matches(file, a) for a in added):
            in_added.append(tid)
        else:
            elsewhere.append(tid)
    failing = {a for a in added if any(_matches(after[t][0], a) for t in in_added)}
    not_run = sorted(a for a in added if not any(
        f not in before_files and _matches(f, a) for f, _ in after.values()))
    return {
        "drop": sorted(failing | set(not_run)),
        "not_run": not_run,
        "missing_after": sorted(t for t in before if t not in after),
        "new_failures_in_added": in_added,
        "new_failures_elsewhere": elsewhere,
        "preexisting_failures": sum(1 for _, failed in before.values() if failed),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--added-file", required=True, help="repo-relative added test paths, one per line")
    args = p.parse_args()
    try:
        with open(args.added_file) as f:
            added = [line.strip() for line in f if line.strip()]
        result = compare(load(args.before), load(args.after), added)
    except (OSError, ValueError) as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
