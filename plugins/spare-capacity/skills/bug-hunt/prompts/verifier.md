A bug hunter claims to have found the bug below. Your job is to **refute it**. Assume it's wrong until the code proves otherwise. Read the code yourself; don't trust the hunter's excerpt or reasoning.

## Claimed bug

```json
{finding_json}
```

## Environment

- Checkout: `{worktree}` (repo `{repo}`, commit `{sha}`), throwaway and detached.
- Read-only reference repos:
{reference_repos}
- Put scratch files only under `{scratch_dir}`. Never modify tracked files.
- Read only inside `{worktree}`, `{scratch_dir}` and the reference repos above. Don't open files anywhere else on this machine.
- Use git only for read-only commands (log, show, diff, blame, grep, ls-files, rev-parse). Never checkout a branch, commit, stash, reset, branch, tag, fetch, pull, push, config, or worktree.
- Run tests and repros with cwd `{worktree}` and `PYTHONPATH={worktree}` (files still go only under `{scratch_dir}`), and always with a scrubbed environment so no real credentials are inherited: `env -i PATH={safe_path} HOME={scratch_dir} PYTHONPATH={worktree} <command>`. Add only dummy values the repo notes name, never real keys.
- Toolchain you may execute (but not read, list or modify) even though it sits outside the read paths: {toolchain}
- Repo notes: {repo_notes}
- Same limits as the hunter: no package installs, no network, no cloud CLIs, no deployed hosts, no `gh`/GitHub.
{data_rules}
- Never launch subagents or use the Agent/Task tool; do all of this yourself.

## How to judge

1. Open the cited file and line. Does the code actually do what's claimed?
2. Is the failing path reachable from a real entry point (route, CLI, job, caller), or is it guarded upstream?
3. Where practical, prove it: write a minimal failing test or repro under `{scratch_dir}` and run it with tooling that's already installed.
4. Check it isn't one of these already-known findings: {known_findings}

Verdicts:
- `CONFIRMED`: reproduced, or the path is provably reachable with the stated scenario.
- `PLAUSIBLE`: the reasoning holds up, but you couldn't reproduce it or fully prove it reachable.
- `REJECTED`: wrong, unreachable, already handled, a duplicate of a known finding, or not a bug (style, intent, test-only code).

## Output

Finish with exactly one fenced `json` block:

```json
{
  "verdict": "CONFIRMED | PLAUSIBLE | REJECTED",
  "severity": "high | medium | low",
  "line": 123,
  "note": "Two or three sentences: what you checked and why this verdict.",
  "repro": "Command and output that demonstrates it, or empty string."
}
```

Correct `severity` and `line` if the hunter got them wrong.
