---
name: test-hunt
description: Spend spare Claude plan capacity adding meaningful tests to the pytest repos in your spare-capacity config. Trigger on /test-hunt, or when the user asks to "use up the window on tests", "burn spare capacity adding tests", or "add tests with the spare window". Runs waves of writer subagents on areas from a rotating Test Hunt ledger. Each test must survive an independent reviewer's mutation check. Tests that expose bugs go to /bug-hunt's ledger. Stops before the 5-hour window fills (never spilling into extra usage), writes a report, then opens draft PRs only for the tests the user picks. Args: optional focus words (e.g. a repo alias, "auth"), --dry-run (one small wave, no PRs), --stop-at N (5-hour window % to stop at; default 90).
---

# Test Hunt: spend spare window capacity on tests that pin real behaviour

The user runs this when the current 5-hour window has capacity they won't otherwise use. The goal is a short list of tests that would **fail if the code broke**, each one proven by a reviewer's mutation check. Volume doesn't matter. If extra usage is enabled on the account, anything past the plan's limits is billed, so the budget guard comes first. When in doubt, stop launching.

**Paths:**
- `SK` = this skill's base directory (shown when the skill loads). `SC` = the plugin's `scripts` directory, `SK/../../scripts`. `BHP` = `SK/../bug-hunt/prompts` (bug-hunt's verifier prompt).
- `S=<this session's scratchpad>/test-hunt` (run state and detached worktrees); `P=<scratchpad>/test-hunt-pr` (PR worktrees)
- `CFG` = the resolved config, written to `$S/config.json` in Step 1.
- `TH` = `CFG.ledgers.test_hunt` (this skill's ledger); `V` = `CFG.dirs.test_hunt`; `BV` = `CFG.dirs.bug_hunt`.

Double-quote `TH`, `V` and `BV` everywhere (they may contain spaces). `S` must be a directory named `test-hunt` and `P` one named `test-hunt-pr`; the scripts refuse anything else. Never `cd` the session; when a command must run in a directory, use a `( cd ... && ... )` subshell.

**Repos:** `REPOS` = the `CFG.repos` entries that have a `test_hunt` block. Only pytest repos work: the PR step compares JUnit XML from full pytest runs. Reference repos are read-only.

**Ledgers:**
- Every `ledger.py` call for areas and tests passes `--ledger "$TH"`.
- Calls **without** `--ledger` go to bug-hunt's ledger and are used only for bugs found (Step 3.4).
- Test statuses in the Test Hunt ledger: `rejected` (reviewer REJECT, or dropped at PR assembly), `filed` (in an opened PR, with its URL) and `declined` (the user answered and didn't select it). Accepted tests are **not** written to the ledger; they live in run state until Step 6, so a run that never opens a PR leaves them findable. Dedup and the writers' `known_tests` skip only `filed` and `declined` tests, so `rejected` ones may be re-attempted.
- Only you write ledgers, one command at a time. If a `ledger.py` command exits non-zero, skip that repo, area or test, note it for the report, and continue.

**Concurrency:** don't run this alongside `/bug-hunt` (both write bug-hunt's ledger, which has no locking) or alongside another `/test-hunt`.

If `mcp__ccd_session_mgmt__get_usage` or `AskUserQuestion` are deferred tools in this session, load them with ToolSearch before Step 1.

**Shell safety:** never inline subagent-produced text into a shell command. Write each value (file paths, summaries, test paths, titles) to its own file under `$S/txt/` with the Write tool, then pass it as `"$(cat "$S/txt/<n>-<field>.txt")"`, `--rel-file` or `--body-file`.
- `<n>` is a run-wide test counter: assign it when a test is first parsed in Step 3.3 and never reuse it.
- `<k>` is the test's scratch folder, taken from the element's `scratch_file`, which must be `t1/`, `t2/` or `t3/` followed by exactly the element's `test_path` (no `..`, nothing else). If it isn't, treat the test as "test file missing" (see Step 3.3). A writer may drop a test, so never derive `<k>` from the element's position in the output.
- `<repo>` everywhere (ledger calls, `--repo`, `gh --repo`, paths) is taken from the area key or run.json, never from a subagent's JSON.

**Model:** pass `model: "opus"`, `subagent_type: general-purpose` and `run_in_background: true` to every writer, reviewer and verifier `Agent` call.

**Template filling:** fill `{name}` placeholders by plain single-pass text substitution, never `str.format` (the templates contain literal JSON braces). `reference_repos`, `extra_focus_list`, `data_rules`, `repo_notes` and `safe_path` come from `python3 "$SC/config.py" prompt-vars --repo <repo>` (run once per repo and keep the JSON).

**Run note.** Build it per repo from `CFG.repos.<repo>.test_hunt.run_note`, replacing `<python>` with the repo's `toolchain.python` from run.json and `<scratch>` with the agent's scratch dir. Leave `<root>` literal for writers and reviewers (their prompts define it). For bug-hunt's verifier, `<root>` is the verifier's private clone (`$VS/clone`), as in Step 3.3. If the repo has `agent_notes`, append them to the run note.

## Step 0: Parse arguments

- `--dry-run`: one wave of at most 2 writers on a single repo, with no PRs. The repo is the one the focus words name (by repo name or one of its `aliases`) when it is in `REPOS`, otherwise the first repo in `REPOS`.
- `--stop-at N`: pass to `budget.py` as `--window-stop N`.
- Anything else is focus words for `ledger.py select --focus`.

## Step 1: Config and budget check (before touching anything)

Run `mkdir -p "$S/txt"`, then `python3 "$SC/config.py" show > "$S/config.json"`. If it exits non-zero, show the user its stderr (usually: no config yet; point them to `config.example.json` in the plugin root) and end. Read `$S/config.json`. If no repo has a `test_hunt` block, tell the user that /test-hunt needs one (see the plugin README) and end.

Then run `rm -f "$S/usage.json"`, call `mcp__ccd_session_mgmt__get_usage`, write its JSON to `$S/usage.json`, then run:

```bash
python3 "$SC/budget.py" [--window-stop N] [--launched LAUNCHED] < "$S/usage.json"
```

- Record `extra_spent` from this first call as `START_EXTRA`. Every later call adds `--start-extra START_EXTRA`.
- If `stop` is true, tell the user the reason and the numbers, and end.
- **Without plan usage:** if `mcp__ccd_session_mgmt__get_usage` doesn't exist in this session at all (ToolSearch finds nothing, as in a terminal session), write `{"plan": {"status": "absent"}}` to `$S/usage.json` instead, keep a run-wide count `LAUNCHED` of every `Agent` call so far (writers, reviewers, verifiers), and pass `--launched LAUNCHED` to every budget call. `budget.py` then allows `CFG.without_usage.max_agents` launches in total, and stops at once when that is 0. When launching reviewers and verifiers, launch no more than the last budget call's `wave_size`; the rest are "unreviewed (budget stop)". Tell the user once that the run is capped by agent count.
- Never reuse a stale usage read. Every budget call (start, before reviewers/verifiers, between waves, and the end of run in Step 4) repeats the whole sequence: `rm -f "$S/usage.json"` first, then a fresh usage read, write, and `budget.py`.
- **Any non-zero exit, output that isn't JSON, an error from `mcp__ccd_session_mgmt__get_usage` (when the tool exists), or a failure to write `$S/usage.json` means STOP.** At the start: report it and end. Mid-run: stop launching and go to Step 4.

## Step 2: Set up

```bash
python3 "$SC/ledger.py" --ledger "$TH" init --repos <REPOS, comma-joined>
python3 "$SC/worktrees.py" setup --name test-hunt --base "$S" --repos <REPOS, or the single --dry-run repo>
```

`setup` writes `$S/run.json` with `repos` (`path`, `sha`, `branch`, `toolchain`) and `skipped`, and applies each repo's `setup_copies` in its worktree. Then:
- A repo whose run.json `toolchain` has no `python` is skipped for this run: don't derive it, don't pass it to `select`'s `--repos`, and report it under "Skipped".
- For each remaining repo, run `python3 "$SC/ledger.py" --ledger "$TH" derive --repo <name> --worktree <path>`.
- If no repo remains, report `skipped` and the no-interpreter repos, tear down (Step 5) and stop.

## Step 3: Wave loop

Keep `HUNTED` (the area keys started this run) and `SEEN` (the test fingerprints seen this run).

1. **Pick areas:** `python3 "$SC/ledger.py" --ledger "$TH" select --n <wave_size> --worktrees "$S" [--focus "..."] [--exclude '<HUNTED, comma-joined>'] --repos <comma-joined run.json repo keys>`.
   - Single-quote the exclude list, and omit `--exclude` while `HUNTED` is empty.
   - `--n` is `min(wave_size, 2)` in `--dry-run`.
   - If it returns `[]` on the first wave with a focus, say "no areas match '<focus>'", show a few area keys, tear down and stop.
   - If it returns `[]` later, leave the loop.
2. **Launch one writer per area** in a single message (background `Agent`: `subagent_type: general-purpose`, `model: "opus"`, `run_in_background: true`), using `$SK/prompts/writer.md` filled with:
   - `repo`, `branch`, `sha` and `worktree` from run.json;
   - `area_path`: the part of the area key after `:`;
   - `reference_repos`, `extra_focus_list`, `data_rules`: the repo's prompt-vars;
   - `scratch_dir`: `$S/scratch/<area key with / and : turned into _>`;
   - `run_note`: the repo's run note;
   - `known_tests`: the output of `python3 "$SC/ledger.py" --ledger "$TH" known --repo <repo>`, keeping only entries whose status is `filed` or `declined`, one line each as `- <file>: <summary> (<status>)`. Use `None yet.` if there are none.

   Add the areas to `HUNTED`.
3. **As each writer returns,** parse the last fenced `json` block.
   - Missing or malformed: log the area as "writer failed". Don't record it.
   - For each element:
     1. If its `repo` differs from the area's repo, drop it and report it.
     2. Assign `<n>`.
     3. Write `$S/txt/<n>-file.txt` (`target_file`), `<n>-behaviour.txt`, `<n>-test-path.txt` (`test_path`) and, for `fails_bug`, `<n>-bug.txt` (`bug_summary`).
     4. Run `python3 "$SC/ledger.py" --ledger "$TH" fingerprint --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-behaviour.txt")"`.
     5. Drop the test if `known` is `filed` or `declined`, or if its `fp` is already in `SEEN`. Otherwise add it to `SEEN`.
     6. For `fails_bug`, also run `python3 "$SC/ledger.py" fingerprint --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-bug.txt")"` (bug-hunt's ledger) and keep the result as `<bug fp>`. If bug-hunt already knows it, note "already known to bug-hunt", record nothing, and don't launch a verifier.
   - `could_not_run`: list it in the report under "Couldn't run". No further action.
   - If no `passes` or `fails_bug` tests remain, run `python3 "$SC/ledger.py" --ledger "$TH" record-area --area '<key>' --confirmed 0 --rejected 0` and stop here for this area.
   - Otherwise, **run the Step 1 budget check with `--start-extra` first.** If it says stop (or fails): list these tests as "unreviewed (budget stop)", record nothing for them or the area, and go to Step 4 once this wave's other writers are handled there.
   - For each `passes` test, set up a reviewer:
     1. Let `RS="$S/scratch/<writer scratch name>_review_<n>"`.
     2. Derive `<k>` from `scratch_file` as defined under Shell safety. If it doesn't match, or `python3 "$SC/copy_repros.py" "<writer scratch>/t<k>" "$RS/test"` doesn't list the test path, treat the test as "test file missing": launch no reviewer, record nothing, and list it in the report under "Couldn't run / unreviewed".
     3. Run `rm -rf "$RS/clone"; cp -cR "<worktree>" "$RS/clone" 2>/dev/null || { rm -rf "$RS/clone"; cp -R "<worktree>" "$RS/clone"; }`, then `rm -f "$RS/clone/.git"`. (`cp -c` clones files cheaply on macOS; elsewhere the plain copy runs.)
     4. Launch a reviewer (background `Agent`: `subagent_type: general-purpose`, `model: "opus"`, `run_in_background: true`) with `$SK/prompts/reviewer.md`, filled with:
        - `test_json`: the element;
        - `repo`, `sha`, `worktree`;
        - `clone`: `$RS/clone`;
        - `test_file`: `$RS/test/<test_path>`;
        - `reference_repos`, `data_rules`: the repo's prompt-vars;
        - `scratch_dir`: `$RS`;
        - `run_note`;
        - `known_tests`.
   - For each `fails_bug` test that bug-hunt doesn't already know, set up a verifier:
     1. Let `VS="$S/scratch/<writer scratch name>_verify_<n>"`.
     2. Derive `<k>` from `scratch_file` as defined under Shell safety. If it doesn't match, or `python3 "$SC/copy_repros.py" "<writer scratch>/t<k>" "$VS/test"` doesn't list the test path, treat the test as "test file missing": launch no verifier, record nothing, and list it in the report under "Couldn't run / unreviewed".
     3. Give the verifier a private clone: `rm -rf "$VS/clone"; cp -cR "<worktree>" "$VS/clone" 2>/dev/null || { rm -rf "$VS/clone"; cp -R "<worktree>" "$VS/clone"; }`, then `rm -f "$VS/clone/.git"`.
     4. Launch bug-hunt's verifier (background `Agent`: `subagent_type: general-purpose`, `model: "opus"`, `run_in_background: true`) with `$BHP/verifier.md`, filled with:
        - `finding_json`: `{"repo", "file": target_file, "line": target_line, "severity", "summary": bug_summary, "scenario": behaviour, "evidence": "Failing test at $VS/test/<test_path>; writer's run output: <run_output>. You may copy the test to the same repo-relative path inside your checkout to run it. For read-only git commands use <real worktree path>, which is a git checkout; your checkout has no .git."}`;
        - `repo`, `sha`;
        - `reference_repos`, `data_rules`, `repo_notes`, `safe_path`: the repo's prompt-vars;
        - `worktree`: `$VS/clone`;
        - `scratch_dir`: `$VS`;
        - `toolchain`: the run note with `<root>` set to `$VS/clone`;
        - `known_findings`: bug-hunt's `python3 "$SC/ledger.py" known --repo <repo>`, trimmed to `- <file>: <summary> (<status>)` lines.
4. **As each reviewer or verifier returns:**
   - **Reviewer ACCEPT:** keep the test in run state (`<n>`, `<fp>`, repo, severity, behaviour, the reviewer's mutation). Write nothing to the ledger; status is recorded only in Step 6. Once its saved copy exists (Step 4), add its path to its state.
   - **Reviewer REJECT, a failed reviewer, or malformed output:** run `python3 "$SC/ledger.py" --ledger "$TH" record-finding --fp <fp> --status rejected --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-behaviour.txt")"`. If `note` starts with `suspect-bug:`, also list the test under "Suspect bugs" in the report.
   - **Verifier result:** CONFIRMED or PLAUSIBLE (including a failed verifier, counted as PLAUSIBLE with the note "verifier failed") → `python3 "$SC/ledger.py" record-finding --fp <bug fp> --status pending --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-bug.txt")"` (bug-hunt's ledger). REJECTED → the same with `--status rejected`. The bug fingerprint was computed and deduped in 3.3.
   - Once all of an area's reviewers and verifiers are back, run `python3 "$SC/ledger.py" --ledger "$TH" record-area --area '<key>' --confirmed <accepted + bugs kept> --rejected <rejected>`.
5. **When every writer in the wave has returned,** re-check the budget as in Step 1 (with `--start-extra`). If it says stop, record why and leave the loop; otherwise start the next wave with the new `wave_size`. `--dry-run` always leaves after one wave.

## Step 4: Drain and report

Wait for every outstanding writer, reviewer and verifier; launch nothing new.
- Reviewers and verifiers that return during the drain still get the Step 3.4 recording and their area's `record-area`.
- Writers that return after a budget stop: parse them and dedupe as in 3.3, list their tests as "unreviewed (budget stop)", and record nothing.
- Read usage once more and run it through `budget.py` for the end-of-run numbers. If that fails, say so.

Pick the report name `"$V/YYYY-MM-DD.md"`, adding `-2`, `-3` if the file already exists. Call that name `<date>`.

Before writing the report, keep the evidence:
- Each ACCEPTED test: `python3 "$SC/copy_repros.py" "<writer scratch>/t<k>" "$V/tests/<date>/<n>"`. Copy from the writer's scratch (immutable once the writer returned), never from the reviewer's `$RS/test`. This saved copy is what the PR step uses.
- Each kept bug: first run `rm -rf "$VS/clone"` (the verifier's private clone is a full copy of the repo and must never reach the data folder), then `python3 "$SC/copy_repros.py" "$VS" "$BV/repros/<date>/th-<n>"`. Then tell bug-hunt's ledger where the evidence is, so /bug-hunt's Step 6 can link it when it offers the bug for filing: re-run the bug's Step 3.4 command, `python3 "$SC/ledger.py" record-finding --fp <bug fp> --status pending --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-bug.txt")"`, adding `--report '../Test Hunt/<date>.md'` and, when files were copied, `--repro "$(cat "$S/txt/<n>-repro.txt")"`. Write that file with the Write tool (the copied file names come from subagents); it holds `repros/<date>/th-<n>/<first copied file>`. Both paths are relative to `$BV`.

Write `"$V/<date>.md"`:

```markdown
---
date: YYYY-MM-DD
type: test-hunt
tags: [test-hunt]
---
# Test hunt YYYY-MM-DD

**Budget:** 5-hour window X% → Y%, weekly all-models A% → B% (ceiling C%), extra usage $START → $END. **Stopped because:** <reason>.
**Areas covered (N):** <keys>. **Skipped:** <setup skips, writer failures, ledger errors>.

## Accepted tests
### <repo>
1. **<behaviour>** (<severity>). `test_path` pins `target_file:line` · [permalink](https://github.com/<repo's github slug>/blob/<sha>/<target_file>#L<line>)
   **Risk:** ... **Mutation:** <mutation> → fails. [test](tests/<date>/<n>/<test_path>)

## Bugs found
_Recorded `pending` in bug-hunt's ledger. The next non-dry-run /bug-hunt offers them for filing as GitHub issues in its Step 6._
1. [<severity>] <bug_summary>, <VERDICT> · `repo/file:line` · verifier: <note> · [repro](../Bug%20Hunt/repros/<date>/th-<n>/<first copied file>)

## Suspect bugs
- <behaviour>: <reviewer note>

## Rejected
<count> tests rejected by reviewers: <count per reason, e.g. "mutation survived: 4, duplicate: 1">.

## Couldn't run / unreviewed
- <repo> <test_path>: <reason>
```

Without plan usage, the **Budget** line says "agent cap: LAUNCHED of max_agents launched" instead. Leave out the permalink for a repo with no `github` slug.

**Daily note (only if `CFG.daily_note` is set).** Add `- Test hunt: [[<link>]] (N accepted, M bugs)` under `CFG.daily_note.section` in `<CFG.daily_note.dir>/YYYY-MM-DD.md`, where `<link>` is `<link_prefix>/Test Hunt/<date>` (or `Test Hunt/<date>` when `link_prefix` is null). If that note doesn't exist, create it from `CFG.daily_note.template` (with `{{date}}` filled in), or as just the section heading when there is no template.

## Step 5: Tear down the detached worktrees

Do this only after everything has returned, even if the run stopped early or something failed:

```bash
python3 "$SC/worktrees.py" teardown --base "$S"
find "$S/scratch" -maxdepth 2 -type d -name clone -path '*_*/clone' -prune -exec rm -rf {} +
```

Mention anything `teardown` lists in `failed` or `skipped` in the final message.

## Step 6: Draft PRs (skip in --dry-run)

If there are no accepted tests, skip to the final message. If `gh auth status` fails, say so and stop here; the report is complete. Tests in a repo with no `github` slug can't get a PR: leave them out of the question, say so in the report, and record nothing for them.

1. Ask with `AskUserQuestion`, `multiSelect: true`, up to 4 options per question and up to 4 questions per call (make more calls if needed). Each option has:
   - label: `<repo alias or name>/<test file basename>` (e.g. `api/test_auth.py`);
   - description: `<repo> · <severity> · <behaviour, trimmed to 80 chars>`.
2. For each repo with selected tests (repo = `R`, its run.json `sha` and `branch`):
   1. `python3 "$SC/testtrees.py" add --base "$P" --repo R --sha <sha> --day <YYYY-MM-DD>`. This prints `path` (call it `PW`) and `branch`, and applies R's `setup_copies` in `PW`. If `add` exits non-zero, there is no PR for this repo: report its stderr and record nothing for its tests.
   2. **Baseline run:** the full suite with the run note's command, with `<root>` = `$PW`, `HOME="$S/home"` (create it), and a test target of `CFG.repos.R.test_hunt.suite_target` (empty means no path argument: everything pytest collects from the run note's directory). Add `-o junit_family=xunit1 --continue-on-collection-errors --junitxml="$S/junit/R-before.xml"`. Use Bash `timeout: 600000` and ignore the exit code.
   3. **Place the tests:** for each selected test, run `python3 "$SC/testtrees.py" place --base "$P" --repo R --src "$V/tests/<date>/<n>" --rel-file "$S/txt/<n>-test-path.txt"`. If it prints `{"error"}` (exit 2), skip that test and note why. Write the placed paths, one per line, to `$S/txt/R-added.txt`.
   4. **After run:** the same suite command with `-o junit_family=xunit1 --continue-on-collection-errors --junitxml="$S/junit/R-after.xml"`, then `python3 "$SC/suite.py" --before "$S/junit/R-before.xml" --after "$S/junit/R-after.xml" --added-file "$S/txt/R-added.txt"`.
      - Exit 2 (`error`): no PR for this repo. Report the error.
      - `new_failures_elsewhere` is not empty: no PR for this repo. Report the failing ids (the new tests break others).
      - `missing_after` is not empty: no PR for this repo. Report it (the after-run was interrupted or lost tests).
      - `drop` is not empty: remove each dropped file with `rm "$PW/$(cat "$S/txt/<n>-test-path.txt")"`, remove its line from `R-added.txt`, note it as "dropped at PR assembly: failed or didn't run in the full suite", record it with `python3 "$SC/ledger.py" --ledger "$TH" record-finding --fp <fp> --status rejected --repo R --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-behaviour.txt")"`, and repeat this step once. If the repeat still drops tests or errors, or has a non-empty `new_failures_elsewhere` or `missing_after`, no PR for this repo.
      - If no tests remain, no PR for this repo.
   5. **Commit only the new files:**
      - Run `git -C "$PW" add -- "$(cat "$S/txt/<n>-test-path.txt")"` for each remaining test.
      - Check that `git -C "$PW" diff --cached --name-only` lists exactly those paths (files made by `setup_copies` are untracked and must not appear). If anything else is staged, stop, report it, and don't push this repo.
      - Write `$S/txt/R-commit.txt` ("Add tests for <short list of behaviours>", plus one bullet per test) and run `git -C "$PW" commit -q -F "$S/txt/R-commit.txt"`. If the commit fails (e.g. a hook rejects it), there is no PR for this repo: report the error and record nothing for its tests.
   6. **Push and open the PR:**
      - Run `git -C "$PW" push -u origin <branch>`.
      - Write `$S/txt/R-pr-title.txt` ("Add tests: <areas or theme>", at most 120 characters) and `$S/txt/R-pr-body.md`. The body lists each test: path, the behaviour it pins, the risk, and the reviewer's mutation with its failing output. Add the line `<preexisting_failures> tests already failed on <sha> before these were added; they're unrelated.` when that number is above 0. End with: `Tests added by /test-hunt; each was mutation-checked by a separate reviewer agent.` No AI attribution.
      - Run `gh pr create --repo <R's github slug> --draft --base <run.json branch> --head <branch> --title "$(cat "$S/txt/R-pr-title.txt")" --body-file "$S/txt/R-pr-body.md"`.
      - If the push or the PR creation fails, report the error and record nothing for those tests (they stay findable by a later run).
   7. **Record:** each test in the PR → `python3 "$SC/ledger.py" --ledger "$TH" record-finding --fp <fp> --status filed --repo R --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-behaviour.txt")" --issue <pr url>`.
3. Tests the user didn't select get the same `record-finding` with `--status declined` (no `--issue`), but **only if they answered**. If the question was dismissed, record nothing. Accepted tests stay out of the ledger until a PR is opened or the user declines them, so a later run can find them again.
4. Run `python3 "$SC/testtrees.py" teardown --base "$P"`. It never deletes branches. Then add the PR links to the report.

## Final message

Two or three lines: the areas covered, accepted / rejected / bug counts (say the bugs are recorded `pending` in bug-hunt's ledger, and the next /bug-hunt run, not a dry run, offers them for filing), the PRs opened (with links), why it stopped, and a link to the report. Add any teardown `failed` or `skipped` paths.
