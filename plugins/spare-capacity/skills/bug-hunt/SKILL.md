---
name: bug-hunt
description: Spend spare Claude plan capacity hunting bugs across the repos in your spare-capacity config. Trigger on /bug-hunt, or when the user asks to "use up the window", "burn spare capacity on bug hunting", or "hunt for bugs" across their repos. Runs waves of hunter subagents on areas picked from a rotating coverage ledger, has every claimed bug independently refuted by a verifier, stops before the 5-hour window fills (never spilling into extra usage, sparing the weekly limit unless its reset is near), writes a ranked report, then files GitHub issues only for findings the user approves. Args: optional focus words (e.g. a repo name, "auth"), --dry-run (one small wave, files nothing), --stop-at N (5-hour window % to stop at; default 90).
---

# Bug Hunt: spend spare window capacity on verified bugs

The user runs this when the current 5-hour plan window has capacity they won't otherwise use. The goal is a short list of **real, verified** bugs. Volume doesn't matter. Spending real money does: if extra usage is enabled on the account, anything past the plan's limits is billed, so the budget guard is the most important part of this skill. When in doubt, stop launching.

**Paths:**
- `SK` = this skill's base directory (shown when the skill loads). `SC` = the plugin's `scripts` directory, `SK/../../scripts`.
- `S=<this session's scratchpad>/bug-hunt` (run state and worktrees)
- `CFG` = the resolved config, written to `$S/config.json` in Step 1.
- `V` = `CFG.dirs.bug_hunt` (ledger `coverage.json` and reports). It may contain spaces (the default ends in "Bug Hunt"): double-quote it in every shell snippet.

Reach repos only by absolute path; never `cd` the session. `S` must stay a directory named `bug-hunt` (`worktrees.py setup` raises `ValueError` otherwise), so always use `<scratchpad>/bug-hunt`.

**Hunted repos** are the `CFG.repos` entries with `hunt: true`. `CFG.reference_repos` are never hunted; they are only read-only context for the subagents.

**Constants** (tune here):
- `HUNTER_MODEL = "opus"`. Pass this explicitly to every hunter and verifier `Agent` call, and state `subagent_type: general-purpose` and `run_in_background: true` explicitly alongside it. A session's default subagent model may be a cheaper one; this skill opts into the stronger model on purpose, because the point is to spend spare capacity well.
- Budget thresholds live in `SC/budget.py`.

If `mcp__ccd_session_mgmt__get_usage`, `SendMessage` or `AskUserQuestion` are deferred tools in this session, load them with ToolSearch before Step 1.

Don't run two /bug-hunt sessions at once: `worktrees.py setup` prunes other sessions' bug-hunt worktrees.
Don't run /bug-hunt while /test-hunt is running either: test-hunt records the bugs it finds in this skill's ledger, and the ledger has no locking.

**Only you (the orchestrator) write the ledger.** Subagents never run `ledger.py record-*`. Run `ledger.py` commands one at a time, never in parallel: the ledger is a single JSON file with no locking. If any `ledger.py` command exits non-zero, skip that repo (derive) or that wave/area (select, record-*), note it in the report, and continue; if nothing is left to hunt, stop (go to Step 4).

**Never inline subagent-produced text into a shell command.** Summaries, file names, issue titles and search words all come from reading arbitrary repo content, so `$(...)`, backticks or `"` in them would execute or break the command. Write each free-text value to its own file under `$S/txt/` with the Write tool and pass it as `"$(cat "$S/txt/<name>.txt")"`. Issue bodies go through `--body-file`. `<n>` is a run-wide finding counter: unique across the whole run (never reset per hunter or wave) and assigned to each finding when it is first parsed in Step 3.3. Every `$S/txt/<n>-*.txt` file (file, summary, search, body) for that finding uses that same `<n>`, so files never collide across hunters. This applies to every `--summary`, `--file`, `--title` and `--search` below, wherever the snippets show `"<summary>"` or similar.

## Step 0: Parse arguments

- `--dry-run`: one wave of at most 2 hunters (wave size is `min(wave_size, 2)`) on a single repo (the focus repo if the focus words name a hunted repo or one of its `aliases`, else the first hunted repo in `CFG.repos`). No issues are filed.
- `--stop-at N`: pass as `--window-stop N` to `budget.py`.
- Everything else is focus words for `ledger.py select --focus`.

## Step 1: Config and budget check (before touching anything)

Run `mkdir -p "$S/txt"`, then `python3 "$SC/config.py" show > "$S/config.json"`. If it exits non-zero, show the user its stderr (usually: no config yet; point them to `config.example.json` in the plugin root) and end. Read `$S/config.json` with the Read tool.

Then the budget check. Run `rm -f "$S/usage.json"`, so a stale read can never be reused. Then call `mcp__ccd_session_mgmt__get_usage`, write its JSON output to `$S/usage.json`, and run:

```bash
python3 "$SC/budget.py" [--window-stop N] [--launched LAUNCHED] < "$S/usage.json"
```

Record `extra_spent` from this first call as `START_EXTRA`; every later call passes `--start-extra START_EXTRA`. If `stop` is true, tell the user the reason and the numbers and end without doing anything else.

**Without plan usage.** If `mcp__ccd_session_mgmt__get_usage` doesn't exist in this session at all (ToolSearch finds nothing, as in a terminal session), write `{"plan": {"status": "absent"}}` to `$S/usage.json` instead of calling it, and keep a run-wide count `LAUNCHED` of every `Agent` call made so far (hunters and verifiers). Pass `--launched LAUNCHED` to every budget call. `budget.py` then allows `CFG.without_usage.max_agents` launches in total, and stops at once when that is 0. Tell the user once that the run is capped by agent count, not by plan usage.

The guard fails closed by crashing: on malformed usage JSON `budget.py` exits non-zero with a traceback and prints no JSON. **Any non-zero exit, output that isn't parseable JSON, an error from `mcp__ccd_session_mgmt__get_usage` (when the tool exists), or a failure to write `$S/usage.json`, means STOP.** Report it to the user and don't launch anything. This applies to every budget call, including the re-checks between waves and before verifiers (there: stop launching, go to Step 4). Every budget call repeats the whole sequence: `rm -f "$S/usage.json"` first, then a fresh usage read.

## Step 2: Set up

```bash
python3 "$SC/ledger.py" init
python3 "$SC/worktrees.py" setup --base "$S" [--repos <dry-run repo>]
```

`setup` fetches each hunted repo's `default_branch`, makes a detached worktree, applies the repo's `setup_copies` (tracked templates copied to their untracked targets), prints the run JSON and writes it to `$S/run.json`. For each repo in its `repos` (`path`, `sha`, `branch`), run `python3 "$SC/ledger.py" derive --repo <name> --worktree <path>`. Note anything in `skipped` for the report. The `sha` is the fetched default-branch tip; use it everywhere a prompt or permalink needs a sha.

If `repos` is empty, report the `skipped` reasons to the user, tear down (Step 5), and stop.

For each repo in run.json, run `python3 "$SC/config.py" prompt-vars --repo <name>` once and keep its JSON (`reference_repos`, `extra_focus`, `data_rules`, `repo_notes`, `safe_path`) for filling that repo's prompts.

## Step 3: Wave loop

Keep a list `HUNTED` of area keys started this run.

1. **Pick areas:**
   `python3 "$SC/ledger.py" select --n <wave_size> --worktrees "$S" [--focus "..."] [--exclude '<HUNTED joined by commas>'] --repos <comma-joined keys of run.json "repos">`. Single-quote the exclude list (area keys can contain `(` and `)`), and omit `--exclude` entirely when `HUNTED` is empty (argparse breaks on `--exclude --repos`). Always pass `--repos`, so a repo that setup skipped is never selected (in `--dry-run` the list is the single dry-run repo). Use `min(wave_size, 2)` as `--n` in `--dry-run`.
   - If it returns `[]` on the first wave and a focus was given, tell the user "no areas match '<focus>'", show a few area keys from the ledger, tear down (Step 5), and stop.
   - If it returns `[]` later, every eligible area is done; leave the loop.
2. **Launch one hunter per area**, all in a single message, as background `Agent` calls (`subagent_type: general-purpose`, `model: HUNTER_MODEL`, `run_in_background: true`). Each prompt is `SK/prompts/hunter.md` with these values filled in. Fill each `{name}` by plain text substitution of the literal `{name}` string, in a single pass over the template, so text inside a substituted value (for example `finding_json` or `known_findings`) is never substituted again. Never use Python `str.format` or similar: the templates contain literal JSON braces.
   - `repo`, `branch` and `sha`: from run.json (`sha` is the fetched default-branch tip).
   - `area_path`: the key after the `:`.
   - `worktree`: run.json path.
   - `reference_repos`, `extra_focus`, `data_rules`, `repo_notes`, `safe_path`: from the repo's prompt-vars.
   - Tell hunters and verifiers (the prompts say so) to run tests and repros with cwd `{worktree}` and `PYTHONPATH={worktree}`, writing files only under `{scratch_dir}`.
   - `toolchain`: built from run.json's `toolchain` for that repo. `python` → "`<python>` (the repo's own venv interpreter; use it instead of system python3, e.g. `<python> -m pytest ...`)". `node_modules` → "binaries in `<node_modules>/.bin` (e.g. `<node_modules>/.bin/vitest`), run with `NODE_PATH=<node_modules>` (this resolves CommonJS only; ESM test runners such as vitest may still fail to find packages from the worktree, in which case judge from the code)". Join both if present. If the toolchain is empty, use "None; only system tools are available, so judge from the code if you can't run anything."
   - `scratch_dir`: `$S/scratch/<area key with / and : turned into _>`.
   - `known_findings`: `ledger.py known --repo <repo>` output (a JSON array), trimmed to one line per finding: `- <file>: <summary> (<status>)`. If there are none, use `None yet.`

   Add the areas to `HUNTED`, and the hunters to `LAUNCHED` when counting.
3. **As each hunter returns:** parse the last fenced `json` block.
   - If it is missing or malformed, log the area as "hunter failed" for the report and don't record the area.
   - For each finding, run `ledger.py fingerprint --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-summary.txt")"` (it prints `{"fp": ..., "known": <status or null>}`) and drop any that are already known in the ledger. Also dedupe within the run: keep a set of fingerprints seen this run, and if another hunter already reported the same `fp`, drop the duplicate so it is verified once. Keep `fp` for recording. Assign each kept finding its run-wide `<n>` here, write its `$S/txt/<n>-*.txt` files, and use that `<n>` for the finding's verifier, ledger and issue steps. Take `<repo>` from the area key, never from the finding's JSON.
   - If no findings remain (empty array, or all dropped as known), no verifiers are launched: run `ledger.py record-area --area '<key>' --confirmed 0 --rejected 0` immediately, so the area isn't re-picked.
   - Otherwise, **before launching verifiers**, run the Step 1 budget check with `--start-extra`. If it says stop (or crashes), don't launch them: list these findings in the report as "unverified (budget stop)", write no ledger finding entries for them (so a later run can re-find them), don't record the area, and leave the loop as for a normal stop (go to Step 4). Other hunters of this wave may still be running; Step 4 handles them.
   - Launch one verifier per remaining finding (background `Agent`: `subagent_type: general-purpose`, `model: HUNTER_MODEL`, `run_in_background: true`), using `SK/prompts/verifier.md`, filled the same way (plain substitution): `finding_json` is the finding object, `repo`, `sha`, `worktree`, `toolchain`, the prompt-vars and `known_findings` as for the hunter, and `scratch_dir` is the hunter's with `_verify_<n>` appended. Without plan usage, launch no more verifiers than the last budget call's `wave_size`; the rest of this area's findings are "unverified (budget stop)".
4. **As each verifier returns:** parse its JSON verdict.
   - `REJECTED`: run `ledger.py record-finding --fp <fp> --status rejected --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-summary.txt")"`.
   - `CONFIRMED` or `PLAUSIBLE`: keep it for the report (use the verifier's corrected `severity` and `line`) and run the same `record-finding` with `--status pending`.
   - A verifier that fails or returns malformed output counts as PLAUSIBLE with the note "verifier failed".
   - Once all of an area's verifiers have returned, run `ledger.py record-area --area '<key>' --confirmed <confirmed+plausible> --rejected <rejected>`.
5. **When every hunter in the wave has returned** (verifiers may still be running), re-check the budget as in Step 1 with `--start-extra`.
   - If `stop`, record the reason and leave the loop.
   - Otherwise start the next wave with the new `wave_size`.
   - In `--dry-run`, always leave after the first wave.

## Step 4: Drain and report

Wait for every outstanding hunter and every outstanding verifier. Don't launch anything new. This includes hunters still running in the wave where a budget stop happened at the verifier gate (Step 3.3): as each returns, parse its findings and drop known or run-duplicate ones as in Step 3.3, then list the remainder in the report as "unverified (budget stop)". Write no ledger finding entries for them, don't record their areas as hunted, and launch no verifiers. (Hunters that fail or return no json block are "hunter failed".) Run `rm -f "$S/usage.json"`, read usage once more and run it through `budget.py` (as in Step 1) so the report's end-of-run numbers are real; if that call fails, say so in the report instead of guessing.

Pick the report name first: `"$V/YYYY-MM-DD.md"`, adding `-2`, `-3` if the file exists. Call that name `<date>`.

**Keep the repros before writing the report.** The scratchpad disappears with the session, so for each CONFIRMED or PLAUSIBLE finding copy its verifier's scratch dir into `V`. The script copies only regular source and text files, never follows symlinks, and skips dependency dirs, large files and data:

```bash
python3 "$SC/copy_repros.py" "$S/scratch/<hunter scratch dir name>_verify_<n>" "$V/repros/<date>/<n>"
```

It prints the copied files as a JSON list (relative paths). If the list is empty, the finding gets no repro link.

Then store where the evidence lives, so a later run can still offer the finding if this run's issue question goes unanswered. Re-run the finding's Step 3.4 `record-finding ... --status pending` with `--report '<date>.md'` added and, when files were copied, `--repro "$(cat "$S/txt/<n>-repro.txt")"`, where that file (written with the Write tool, since copied file names come from subagents) holds `repros/<date>/<n>/<first copied file>`. Both paths are relative to `$V`.

Then write `"$V/<date>.md"`:

```markdown
---
date: YYYY-MM-DD
type: bug-hunt
tags: [bug-hunt]
---
# Bug hunt YYYY-MM-DD

**Budget:** 5-hour window X% → Y%, weekly all-models A% → B% (ceiling C%), extra usage $START → $END. **Stopped because:** <reason>.
**Areas hunted (N):** <area keys>. **Skipped:** <repos that failed setup, hunters that failed>.

## Findings
### 1. [high] <summary>, CONFIRMED
`repo/file:line` · [permalink](https://github.com/<repo's github slug>/blob/<sha>/<file>#L<line>)
**Scenario:** ... **Evidence:** ... **Verifier:** <note> **Repro:** <repro> ([repro](repros/<date>/<n>/<first copied file>), only when files were copied)
...

## Rejected
<count> findings rejected by verifiers (kept in the ledger so they aren't re-raised).
```

Without plan usage, the **Budget** line says "agent cap: LAUNCHED of max_agents launched" instead. Leave out the permalink for a repo with no `github` slug. Rank by severity (high → low), CONFIRMED before PLAUSIBLE within a severity.

**Daily note (only if `CFG.daily_note` is set).** Add a line `- Bug hunt: [[<link>]] (N findings)` under `CFG.daily_note.section` in `<CFG.daily_note.dir>/YYYY-MM-DD.md`, where `<link>` is `<link_prefix>/Bug Hunt/<date>` (or `Bug Hunt/<date>` when `link_prefix` is null). If that note doesn't exist, create it from `CFG.daily_note.template` with `{{date}}` filled in, or as just the section heading when there is no template.

## Step 5: Tear down

```bash
python3 "$SC/worktrees.py" teardown --base "$S"
```

Only tear down after every hunter and verifier has returned (worktrees are still in use until then). Do this even if the run stopped early or something failed. It prints `{"removed": [...], "failed": {path: stderr}, "skipped": [...]}`. Mention anything in `failed` or `skipped` in the final message so the user can clean it up.

## Step 6: Propose issues (skip in --dry-run)

If `gh auth status` fails, say so and stop here; the report is still complete, and every finding stays `pending` for the next run.

**Findings to offer.** Two groups, handled identically from step 1 on:
- **This run's:** every CONFIRMED or PLAUSIBLE finding kept in Step 3.4.
- **Earlier:** findings still `pending` in the ledger from before this run. These are /bug-hunt findings whose issue question was dismissed or never asked, and bugs exposed by /test-hunt's tests (which records them here and files nothing itself). Step 3.3 drops them from hunters as already known, so this is the only place they get offered. List them with `python3 "$SC/ledger.py" pending --exclude <this run's kept fps, comma-joined>` (omit `--exclude` when there are none). Each entry has `fp`, `repo`, `file`, `summary`, `date` and, when recorded, `report` and `repro` (both relative to `$V`).
  - Skip, and mention in the final message, any entry whose `repo` isn't in `CFG.repos`.
  - Give each one the next run-wide `<n>`, and write its `file` and `summary` to `$S/txt/<n>-file.txt` and `$S/txt/<n>-summary.txt` with the Write tool. They came from subagents too, so they never go into a command directly.
  - Its source is /test-hunt when `report` starts with `../Test Hunt/` or `repro` contains `/th-`, otherwise an earlier /bug-hunt run.
  - When `report` is set, read that report's entry for the finding to get its severity, verdict, scenario, evidence and permalink. If there is no report or no matching entry, use `?` for severity and verdict and build the issue body from the ledger fields and the repro alone.

A finding whose repo has no `github` slug can't be filed: list it in the report and final message as "not filed (no GitHub repo configured)" and leave it `pending`.

1. For each finding, write 3-5 distinctive words to a file under `$S/txt/` and run `gh issue list --repo <github slug> --state all --search "$(cat "$S/txt/<n>-search.txt")" --json number,title,url,state --limit 5`. Mark it as a likely duplicate if an existing issue clearly describes the same defect. Earlier findings may have been filed by hand since, so expect duplicates there.
2. Ask with `AskUserQuestion`, `multiSelect: true`, one question per up-to-4 findings (up to 4 questions per call; make more calls if needed). This run's findings come first, then earlier ones oldest first. Each option has:
   - label: the short summary
   - description: `<repo> · <severity> · <verdict>`, plus `· earlier run <date>` or `· from /test-hunt <date>` for earlier findings, plus `· possible dup of #N` where one was found
3. For each selected finding, run `gh issue create --repo <github slug> --title "$(cat "$S/txt/<n>-summary.txt")" --body-file "$S/txt/<n>-body.md"`. Write the body with the Write tool. It contains Scenario, Evidence, Repro, a permalink at the hunted SHA (for an earlier finding, the one in its report; omit it if there is none), and `Found by an automated bug hunt; verifier verdict: <VERDICT>.` (for a /test-hunt finding: `Found by an automated test hunt: a new test fails on this bug; verifier verdict: <VERDICT>.`). /bug-fix recognises filed hunt issues by that sentence, so keep it verbatim. Add no AI attribution.
   - **Repro:** when the finding has a stored repro (this run's `$S/txt/<n>-repro.txt`, or an earlier finding's `repro`), name its path relative to `CFG.data_dir` (`Bug Hunt/<repro>`) and, if that file is under 150 lines, paste its contents in a fenced code block so the issue stands on its own. Read the file with the Read tool, never `cat` it into a command.
4. Record the result in the ledger (the ledger keeps each finding's stored `repro` and `report`):
   - Filed findings: `ledger.py record-finding --fp <fp> --status filed --repo <repo> --file "$(cat "$S/txt/<n>-file.txt")" --summary "$(cat "$S/txt/<n>-summary.txt")" --issue <url>`.
   - Unselected findings: the same with `--status declined` (no `--issue`), so they aren't raised again. Do this only if the user actually answered the question. If it was dismissed or unanswered, leave them `pending`; the next run offers them again.

   Add the issue links to the report, listing filed earlier findings under a `## Earlier findings filed` section.

## Final message

Two or three lines (plus any teardown `failed`/`skipped` paths): the number of areas hunted, confirmed and plausible counts, the issues filed with links (saying which came from earlier runs or /test-hunt), why it stopped, and a link to the report.
