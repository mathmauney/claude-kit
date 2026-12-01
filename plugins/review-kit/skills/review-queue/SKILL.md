---
name: review-queue
description: Use when the user runs /review-queue, or asks to "start reviews for everything waiting on me", "kick off my review queue", "review all my pending PRs", or similar — any request to open Claude code-review sessions for the GitHub PRs where their review is requested. Needs the Claude desktop app, which can start sessions. Args: optional extra /code-review args (e.g. "high", "--comment"), --dry-run (list only, start nothing), --include-drafts, --include-archived (also start PRs whose only matching session is archived), --no-watch (don't start the background watcher that re-runs the queue when a new PR arrives).
---

# Review Queue — one code-review session per PR waiting on you

Find every open PR requesting the user's review, drop the ones that already have a Claude session, and start one fresh session per remaining PR, in that PR's repo, running `/code-review <n>`. This session only dispatches; the reviews happen in the new sessions, which follow the `review-kit:pr-review` skill. Afterwards it keeps a background watcher running that wakes it when a new PR requests the user's review.

**Paths:**
- `SK` = this skill's base directory (shown when the skill loads). `SC` = the plugin's `scripts` directory, `SK/../../scripts`.
- `ST` = `~/.claude/state/review-queue` (the watcher's state: `seen.txt`, `dispatched.txt`, `pending.txt`).
- Optional config `~/.config/review-kit/config.json`:
  - `repo_roots`: folders that hold local clones, as `<root>/<repo name>` (a fallback when the app doesn't list a repo);
  - `watch`: `{"tz": "America/New_York", "hours": "8-18", "days": "1-5"}`, the watcher's working hours (default: local time, 08:00–17:59, Mon–Fri).

  Read it with the Read tool if it exists; every field is optional.

**Needs:** the desktop app's session tools (`mcp__ccd_session__start_session`, `mcp__ccd_session__list_start_targets`, `mcp__ccd_session_mgmt__list_sessions`, `mcp__ccd_session_mgmt__search_session_transcripts`, `mcp__ccd_session_mgmt__detach_session`). Load any that are deferred with ToolSearch. If they don't exist in this session (a terminal session), say /review-queue needs the desktop app, show the queue as in `--dry-run`, and stop.

## Step 1: The queue

```bash
gh search prs --review-requested=@me --state=open --json number,title,repository,url,isDraft --limit 100
```

Skip drafts unless `--include-drafts`. If the GitHub MCP server is down, `gh` still works — don't wait on it.

## Step 2: Map each PR to its local repo

Key on `repository.nameWithOwner` (e.g. `acme/web`). Resolve the folder from `mcp__ccd_session__list_start_targets` → `thisComputer.repositories` (folder → owner/name). If the repo isn't listed there, try `<root>/<repo name>` for each configured `repo_roots` entry and confirm `git -C <folder> remote get-url origin` names the same repo. No local clone → don't start anything for it; list it under "no local checkout".

Never start a review session in a folder that isn't a checkout of that PR's repo (a parent folder holding several repos, for instance): the review would run without the code.

## Step 3: Drop PRs that already have a session

PR numbers are only unique per repo (web #378 and api #378 are different PRs), so every match needs the number **and** the repo. Gather candidates with `mcp__ccd_session_mgmt__list_sessions` (`limit: 200`, `include_archived: true`). That result is usually too big to return inline and gets saved to a file; filter it with a short `python3 -I` script (match on `prNumber`, title and `cwd`) instead of reading it. A session's repo is the repo its `cwd` belongs to (a worktree under `<repo>/.claude/worktrees/...` counts as that repo).

A PR **has a session** when a session in the same repo has any of:

- `prNumber` equal to the PR number;
- a title naming the number — `Code review 830`, `PR 378`, `#378`, `review 378` (match the number as a whole word, so 83 doesn't match 830);
- a transcript hit: `mcp__ccd_session_mgmt__search_session_transcripts` with `include_archived: true` for `/code-review <n>` and for `<repo name>/pull/<n>`. Discard hits whose session's `cwd` is in a different repo.

Sessions whose `cwd` isn't inside any repo (a parent folder): a `prNumber` or title match there counts as a match only if a transcript search for `<repo name>/pull/<n>` also hits that session; otherwise list it as "possible match — skipped" and let the user decide.

**Archived matches** usually mean the user finished that review and the request is lingering (or was re-requested after new pushes). Skip them by default and list them separately; start them only with `--include-archived` or when the user says so.

## Step 4: Start the sessions

With `--dry-run`, stop here and print the table.

Otherwise, for each remaining PR, call `mcp__ccd_session__start_session` — mark a chapter first since there will usually be several:

| Field | Value |
|---|---|
| `initiation` | `"user_asked"` (the user invoked this skill) |
| `context` | `"fresh"` |
| `preset` | the saved preset whose `where` is the repo folder from Step 2 (from `list_start_targets` → `presets`). The preset is what files the session under its repo's header in the sidebar; a session started with a bare `cwd` lands under "Default" instead, even though it runs in the right folder. Only when no preset points at that folder, pass `cwd` instead and say in the report that the session will show under Default. |
| `use_worktree` | `true` — several reviews often run in one repo at once, and `/code-review` checks out and merges branches; sharing the primary checkout makes them trample each other and the user's own work |
| `title` | `Code review <n>` — this exact form is what Step 3's title match finds next time |
| `branch_name` | `review-<n>` |
| `prompt` | `/code-review <n>` followed by any passthrough args, and nothing else — the slash command must be the first thing in the message or it won't run as a skill |
| `background` | `Reviewing <owner/repo>#<n> "<PR title>" (<url>), requested from the user on GitHub. Started by /review-queue in a fresh worktree of <repo>; follow the review-kit:pr-review skill, including the follow-up watch for other people's PRs.` |

Don't pass `model` or `effort`; reviews run at the user's own settings.

Start them all in one message; never wait on or poll them.

On a watcher wake (Step 6) the app refuses every `user_asked` start, because the turn was started by an automated event, not by the user. Proposal cards (`own_initiative`) don't help either: they can't carry a preset or `cwd`, so they would run in the wrong folder. So a wake never starts anything; it follows the cheap wake turn in Step 6. When the user replies "start them", start the PRs from that wake with `user_asked` as above; the reply makes it their turn, so the start is allowed. On that reply, skip Steps 1–3's `gh` queue fetch and transcript searches: check only that each PR's URL isn't already in `$ST/dispatched.txt`, map its repo to a preset (Step 2), and start it. Stacked PRs need nothing extra, since `/code-review` takes the PR's base branch from `gh pr view`.

After every start (on a wake reply or a full run), append the started PRs' URLs to `$ST/dispatched.txt`. The watcher reads that file and stays asleep when one of those PRs is re-requested, because its review session's own PR watch already covers new pushes.

Then, in the next message, call `mcp__ccd_session_mgmt__detach_session` for every session just started. Started sessions otherwise nest under this dispatcher chat in the sidebar; detached, each one sits at the top level in its repo's project section, where the user expects to find it. Detaching also stops the reviews from reporting back here, which is fine because this session's job ends at dispatch. If a detach is refused because the session is already detached, ignore it.

## Step 5: Report

One compact table:

- **Started** — `[Code review <n>](#local_<id>)` · repo · PR title
- **Waiting for you to start** — new PRs found on a watcher wake, which can't start sessions itself
- **Already has a session** — PR · linked session (mark archived ones)
- **Skipped** — drafts, possible matches, no local checkout, each with the reason

If nothing was waiting, say so in one line. End with one line on the watcher's state (Step 6).

## Step 6: Keep watching

Skip this with `--dry-run` or `--no-watch`.

1. Seed the last-seen queue from Step 1's result, so a PR that arrives while this run dispatches still counts as new: write the URLs of the PRs Step 1 kept (drafts dropped unless `--include-drafts`), sorted, one per line, to `$ST/seen.txt` (create the folder if needed).
2. Start the watcher with the Bash tool, `run_in_background: true`, running exactly `bash "$SC/watch-review-queue.sh"`, adding `--include-drafts` if this run had it and `--tz`, `--hours`, `--days` from the config's `watch` block when set. Don't write your own loop. It polls every 15 minutes, only during the working hours, retries failed `gh` calls, and exits only when something changes, so its exit is the only notification.
3. When it exits, it prints either:
   - `NEW <url>\t<title>` lines: run the **cheap wake turn** below. Don't re-run Steps 1–3.
   - `ALREADY_RUNNING <pid>`: another watcher (maybe in another session) already covers this; say so in one line and don't start another.

**Cheap wake turn.** A wake is the one turn that runs unattended, all day, so keep it to one tool round trip and no extra lookups. The watcher has already updated `seen.txt`, left out PRs in `dispatched.txt`, and printed the titles.

- In **one message**: read the task output file and the pending file together (`cat <task output>; cat "$ST/pending.txt" 2>/dev/null && rm "$ST/pending.txt"`), restart the watcher (Bash, `run_in_background: true`, same flags) and, if a `PushNotification` tool exists, send one notification (load it with ToolSearch only if it isn't loaded yet). The notification lists the new PRs as `repo#n` and says to reply "start them" in this chat. Run nothing else: no `gh`, no `list_sessions`, no transcript searches, no reseeding, no task-list updates.
- Then end the turn with the PRs as `repo#n title` and the question "Start them?" (through the app's wrap-up box when there is one). At most three lines. No tables.
- The PRs to report are the `NEW` lines from both files, deduplicated. The watcher writes every wake to `pending.txt` because a background task's stdout can be lost across an app restart. If both files are empty, say the wake found nothing in one line; don't assume the queue is clear.
- Don't carry PRs from earlier wakes that the user hasn't answered yet into the new notification or recap; they're still listed in the earlier turn.

The watcher lives as long as this session. Say once, the first time, that it has started and that it ends with the session. Stay quiet otherwise: only report when a wake actually started or proposed something.

## Common mistakes

- Matching on PR number alone across repos → a review silently never starts.
- Starting a session in a parent folder that holds several repos because an older session did.
- Passing `cwd` when a preset exists for the repo → the review is filed under "Default" in the sidebar, not under the repo.
- Putting context before the slash command in `prompt` → the new session reads it as prose and freelances a review instead of running `/code-review`.
- Skipping the detach → every review piles up under the dispatcher chat instead of its repo's section.
- Re-running on archived matches without being asked → duplicate reviews of PRs the user already handled.
- Using `CronCreate`, `/loop` or a hand-written poll loop instead of the watcher script → a turn per tick, or a loop that dies early (zsh doesn't word-split unquoted variables).
- Starting a second watcher after a wake without checking the first one exited → duplicate dispatches.
- Re-running the full queue check on a wake → several `gh` calls, a large `list_sessions` dump and per-PR transcript searches on every wake. That makes wakes the main token cost of keeping the watcher on.
- Forgetting to append started PRs to `dispatched.txt` → every later re-request wakes this chat for a PR that already has a session.
