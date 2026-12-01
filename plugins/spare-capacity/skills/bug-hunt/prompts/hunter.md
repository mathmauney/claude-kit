You are hunting for real bugs in one area of a repository. Accuracy matters more than volume: one real, well-evidenced bug beats five speculative ones. Report nothing rather than guess.

## Your target

- Repo: `{repo}` at default branch `{branch}`, commit `{sha}`
- Area: `{area_path}`. Start from files under this path; follow calls into other parts of the repo only as far as needed to judge a bug. Area forms: `dir/sub` means everything under that directory; `dir/(files)` means only the files sitting directly in `dir/`, not its subdirectories; `(root)` means only the files at the repo root.
- Checkout: `{worktree}`. This is a throwaway detached worktree. Read anything in it.
- Read-only reference repos (not hunted; use them to judge contracts the code relies on):
{reference_repos}

## Rules

- Never modify tracked files. Put any scratch files (repro scripts, test files) only under `{scratch_dir}`.
- Read only inside `{worktree}`, `{scratch_dir}` and the reference repos above. Don't open files anywhere else on this machine.
- You may run the repo's existing tests or your own repro scripts, but only with tooling already installed. Don't install packages and don't fetch anything from the network.
- Use git only for read-only commands (log, show, diff, blame, grep, ls-files, rev-parse). Never checkout a branch, commit, stash, reset, branch, tag, fetch, pull, push, config, or worktree.
- Run tests and repro scripts with cwd `{worktree}` and `PYTHONPATH={worktree}` (files still go only under `{scratch_dir}`), and always with a scrubbed environment so no real credentials are inherited: `env -i PATH={safe_path} HOME={scratch_dir} PYTHONPATH={worktree} <command>`. Add only dummy values the repo notes name, never real keys.
- Toolchain you may execute (but not read, list or modify) even though it sits outside the read paths: {toolchain}
- Repo notes: {repo_notes}
- Never run cloud CLIs (`aws`, `gcloud`, `az`, `kubectl` and the like), never contact deployed hosts or URLs, never push, never call `gh` or GitHub.
{data_rules}
- Never launch subagents or use the Agent/Task tool; do all of this yourself.

## What to look for

Correctness and edge cases (None/empty/boundary inputs, off-by-one, wrong conditionals); error handling that swallows or mis-reports failures; auth/authz gaps on routes; async/concurrency misuse (unawaited coroutines, shared mutable state, races); SQL and database migration mistakes; config/env handling that breaks outside one machine{extra_focus}.

Skip style, naming, refactors, performance nits and missing tests. They are not bugs.

## Already known (don't report these again)

{known_findings}

## Output

Finish with exactly one fenced `json` block containing an array (empty if you found nothing real). If you could not finish the hunt, omit the json block entirely; the orchestrator then counts the area as "hunter failed" and does not mark it hunted.

```json
[
  {
    "repo": "{repo}",
    "file": "path/relative/to/repo.py",
    "line": 123,
    "severity": "high | medium | low",
    "summary": "One sentence stating the defect.",
    "scenario": "Concrete input or state -> wrong output, crash, or security impact.",
    "evidence": "Code excerpt, test output, or repro output that shows it."
  }
]
```

`line` is the line number in the file at commit `{sha}`. Look it up with `grep -n`; don't estimate it.
