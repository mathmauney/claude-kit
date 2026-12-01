# review-kit

A PR review workflow on top of Claude Code's `/code-review`.

| Piece | What it does |
| --- | --- |
| `pr-review` skill | The rules every PR review follows: review against the **current tip** of the target branch, not the merge base; use new-file line numbers in findings; on someone else's PR, end with one-click **Approve / Approve with minor comments / Request changes** buttons that post the previewed review as one GitHub review; then keep a background watch that re-reviews when the author pushes. |
| Hook | When a prompt starts with `/code-review`, tells Claude to load `pr-review`, so the rules apply every time, including in sessions `/review-queue` starts. |
| `/review-queue` | Finds every open PR waiting on your review, skips the ones that already have a Claude session, and starts one `/code-review` session per PR in a fresh worktree of its repo. Then watches for new review requests during your working hours and asks before starting more. **Desktop app only**, since it starts sessions. |
| `scripts/watch-pr.sh`, `scripts/watch-review-queue.sh` | The watchers. Each blocks in a background shell and exits only when something changed, so a quiet watch costs no turns. |

Nothing is posted to GitHub until you click a verdict.

## Requirements

- Claude Code with `/code-review`.
- The [GitHub CLI](https://cli.github.com), signed in (`gh auth login`).
- For `/review-queue`: the Claude desktop app, with local clones of the repos you review. Saved presets per repo keep each review under its repo in the sidebar.

## Config (optional)

`~/.config/review-kit/config.json`:

```json
{
  "repo_roots": ["~/code"],
  "watch": {"tz": "Europe/Berlin", "hours": "9-18", "days": "1-5"}
}
```

| Field | Meaning |
| --- | --- |
| `repo_roots` | Folders holding clones as `<root>/<repo name>`, tried when the app doesn't list a PR's repo. |
| `watch.tz` | Time zone for the queue watcher's working hours. Default: the machine's. |
| `watch.hours` | `H1-H2`: poll from H1 up to but not including H2. Default `8-18`. |
| `watch.days` | `D1-D2` as ISO weekdays (1 = Monday). Default `1-5`. |

The queue watcher keeps its state in `~/.claude/state/review-queue/`.

## Tests

```
python3 -m unittest discover -s plugins/review-kit/tests
```
