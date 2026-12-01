# spare-capacity

Three skills that turn Claude plan capacity you would otherwise not use into verified work on your own repos. Each one stops before the 5-hour window fills and never spends extra usage.

| Skill | What it does | What it leaves you |
| --- | --- | --- |
| `/bug-hunt` | Hunter subagents read one area of a repo each, picked from a rotating coverage ledger. A separate verifier tries to refute every claimed bug. | A ranked report. GitHub issues only for the findings you tick. |
| `/bug-fix` | Picks small open issues (labelled `auto-fix`, or filed by `/bug-hunt`), writes a failing test, then the fix, on its own local branch. A separate reviewer checks that the test fails without the fix. | Local `bugfix/<n>-<slug>` branches and a report. Draft PRs only for the fixes you tick. |
| `/test-hunt` | Writers add tests for risky, untested behaviour. A reviewer keeps a test only if it fails when the code is mutated. Tests that expose a bug go to `/bug-hunt`'s ledger. | A report. One draft PR per repo for the tests you tick. Python/pytest repos only. |

Every subagent runs in a throwaway git worktree with a scrubbed environment and no network access. Nothing is pushed, filed or opened without your answer.

## Requirements

- Claude Code with Opus available. Hunters, verifiers, fixers and reviewers run on Opus; triage runs on Sonnet.
- `git`, `python3` (3.9+), and the [GitHub CLI](https://cli.github.com) signed in (`gh auth login`) for issues and PRs.
- Each repo's dependencies already installed in its checkout: a `.venv` or `venv` in the repo, a shared `<parent>/.venvs/<repo>`, or the `python` you set in the config. `node_modules` is picked up too. Subagents never install anything.

## Budget

The budget guard reads plan usage through the desktop app's usage tool. With that tool available (the Code tab of the Claude desktop app), it:

- stops at 90% of the 5-hour window (lower it with `--stop-at N`);
- keeps the weekly all-models window under a ceiling that rises from 80% to 98% over its last 48 hours;
- stops as soon as extra-usage spend moves.

In a terminal session, or with an API key, plan usage can't be read, and the skills stop before launching anything. To run there anyway, set `without_usage.max_agents` in the config. That caps the number of agents launched in one run. It does **not** stop extra-usage or API spend, so pick a small number.

## Setup

1. Install the plugin, then copy `config.example.json` from this folder to `~/.config/spare-capacity/config.json`. To keep it elsewhere, set `SPARE_CAPACITY_CONFIG`.
2. Edit the config (see below).
3. Check it: `python3 <plugin>/scripts/config.py show`.
4. Start small: `/bug-hunt --dry-run`, `/bug-fix --dry-run`, `/test-hunt --dry-run`.

## Config

| Field | Meaning |
| --- | --- |
| `data_dir` | Where ledgers, reports and saved repros go, in `Bug Hunt/`, `Bug Fix/` and `Test Hunt/` subfolders. An Obsidian vault folder works well. |
| `daily_note` | Optional. `{dir, template, section, link_prefix}`: each run adds a `[[link]]` line to `<dir>/YYYY-MM-DD.md` under `section` (default `## Notes`). The note is created from `template` if it's missing. |
| `reference_repos` | Optional. `[{path, note}]`: repos subagents may read for context (shared schemas, a contract library) but never hunt or change. |
| `hunt_focus` | Optional. Project-specific things for hunters and test writers to look for, on top of the built-in list. |
| `data_rules` | Optional. Rules every subagent gets about data it must not touch. The default forbids real user or production data, keys and `.env` files. |
| `labels` | Names of the opt-in label (`auto-fix`) and the hold label (`needs-decision`) `/bug-fix` uses. |
| `without_usage.max_agents` | Agent cap per run when plan usage can't be read. `0` (the default) means don't run. |
| `safe_path` | Optional. `PATH` for the scrubbed test environment. |
| `repos.<name>` | One entry per repo. The name is used in ledgers and branch keys, and must match `[A-Za-z0-9._-]+`. |

Per repo:

| Field | Meaning |
| --- | --- |
| `path` | The primary checkout. The skills fetch into it and add worktrees, but never change its working tree. |
| `github` | `owner/name`. Without it the repo is hunted, but nothing is filed or fixed. |
| `default_branch` | The branch to hunt, fork fixes from, and target with PRs. Default `main`. |
| `aliases` | Short names for `/bug-fix api#12` and dry-run focus. The GitHub repo name is always an alias. |
| `hunt` / `fix` | Turn `/bug-hunt` or `/bug-fix` off for this repo. Both default to on (`fix` needs `github`). |
| `python` | An interpreter to use instead of the venv the skills find on their own. |
| `setup_copies` | `[[src, dst], ...]` repo-relative: tracked templates copied to untracked files in every new worktree, e.g. a config file tests need. |
| `agent_notes` | Anything every subagent working on this repo must know: dummy env vars to set, a test quirk, a file it must never read. |
| `test_hunt` | Turns on `/test-hunt` for this repo. `run_note` says how to run one pytest file. Use `<root>` for the checkout, `<python>` for the interpreter and `<scratch>` for the agent's scratch dir. `suite_target` is the path the full-suite run passes to pytest (empty for none). |

## How opt-in works for /bug-fix

`/bug-fix` only considers an issue that:

- is open, unassigned, and has no linked or open PR;
- has the `auto-fix` label, or was filed by `/bug-hunt` (it recognises the "Found by an automated bug hunt" line at the end of those issues);
- doesn't have the `needs-decision` label.

Naming issues directly (`/bug-fix api#12 web#3`) waives only the label rule. Each issue is attempted once, until the issue is updated again.

## Tests

```
python3 -m unittest discover -s plugins/spare-capacity/tests
```
