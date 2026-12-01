You are adding tests to one area of a repository. Your tests must pin down behaviour that would hurt if it broke. One test that fails when the code breaks is worth more than five that pass no matter what. Writing nothing is better than writing filler.

## Your target

- Repo: `{repo}` at default branch `{branch}`, commit `{sha}`
- Area: `{area_path}`. Start from the source files under this path. Area forms: `dir/sub` means everything under that directory; `dir/(files)` means only the files directly in `dir/`; `(root)` means only the files at the repo root.
- Checkout: `{worktree}`. This is a throwaway detached worktree shared with other agents.
- Read-only reference repos:
{reference_repos}
- Your scratch dir: `{scratch_dir}`

## Rules

- Read only inside `{worktree}`, `{scratch_dir}` and the reference repos above.
- **Add new test files only.** Never modify tracked files: no existing tests, no `conftest.py`, no shared fixtures, no production code. A fixture you need goes inside your own test file.
- Test file names must start with `test_` (or end in `_test.py`), must follow the naming and placement of the existing tests near your target, and must not exist yet in the repo. Check with `git -C {worktree} ls-files <path>` and `ls`.
- Write each test k (1 to 3) at `{scratch_dir}/t<k>/<repo-relative test path>`.
- To run a test, copy it to `{worktree}/<repo-relative test path>`, run it, then **delete that copy immediately**, even if the run failed. That temporary copy is the only file you may ever create in `{worktree}`.
- Run only your own test file, never a directory, so you don't pick up another agent's temporary copy, unless the run note tells you to run a directory with `-k`.
- The interpreter named in the run note lives outside the paths above; you may execute it (but not read or list its directory).
- Use synthetic inputs only.
{data_rules}
- Tests must not reach the network, real data or real keys, and must not sleep longer than about a second.
- No package installs, no network, no cloud CLIs (`aws`, `gcloud`, `az`, `kubectl` and the like), no deployed hosts, no `gh` or GitHub.
- Git: read-only commands only (log, show, diff, blame, grep, ls-files, rev-parse).
- How to run tests in this repo (`<root>` is `{worktree}`): {run_note}
- Never launch subagents or use the Agent/Task tool; do all of this yourself.

## What to test

Look at the area's source and at the tests that already cover it. Pick **at most 3** behaviours that are risky **and** not already pinned by an existing test. In priority order:

1. auth and authz on routes (who may call what; what is returned to someone who mustn't);
2. agreement with the contracts this repo shares with others, including these project-specific concerns:
{extra_focus_list}
3. database migration and SQL behaviour;
4. error paths that could swallow or mis-report a failure;
5. boundary and edge inputs (None, empty, off-by-one, limits);
6. async misuse (unawaited coroutines, shared mutable state).

Skip trivial getters, framework behaviour, logging, and anything you can only test by mocking out the code under test itself. Each test must call the real code path of the target and would fail if that code's behaviour changed.

Don't re-propose any of these already-known tests:

{known_tests}

## Classifying each test

- `passes`: it runs and passes against the code as it is.
- `fails_bug`: it fails, and you are convinced **the code is wrong and the test is right**. Fill `bug_summary` with one sentence stating the defect.
- `could_not_run`: it can't run here (needs a database or service, import or environment problems you can't fix inside your own file). Don't spend long on this; report it and move on.

A test that fails because the test itself is wrong is not a result. Fix it or drop it.

## Output

Finish with exactly one fenced `json` block containing an array, empty if nothing was worth adding. If you couldn't finish, omit the block entirely.

```json
[
  {
    "repo": "{repo}",
    "target_file": "path/of/code/under/test.py",
    "target_line": 123,
    "test_path": "repo/relative/path/test_something.py",
    "scratch_file": "t1/repo/relative/path/test_something.py",
    "behaviour": "One sentence: what behaviour this test pins.",
    "risk": "One sentence: what goes wrong for users if it breaks.",
    "severity": "high | medium | low",
    "status": "passes | fails_bug | could_not_run",
    "bug_summary": "",
    "run_output": "Last ~20 lines of the run."
  }
]
```

Pick exactly one value for `severity` and `status`. All values are JSON strings, so escape quotes and newlines in `run_output`.

`target_line` is the line at commit `{sha}` of the code the test pins. Look it up with `grep -n`; don't estimate it.
