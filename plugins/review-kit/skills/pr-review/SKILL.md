---
name: pr-review
description: Rules for reviewing a GitHub pull request with /code-review. Use whenever /code-review runs on a PR number (the review-kit hook says so), or when the user asks to review a PR. Covers reviewing against the latest target branch rather than the merge base, using new-file line numbers in findings, offering one-click Approve / Approve with comments / Request changes buttons on someone else's PR, and keeping a background watch that re-reviews when the author pushes.
---

# PR review rules

Follow these alongside /code-review's own instructions. They apply to reviews of a PR (`/code-review <number>`). Reviews of local changes, branches or paths use only the first two sections.

`SK` = this skill's base directory (shown when the skill loads). `SC` = the plugin's `scripts` directory, `SK/../../scripts`.

## Line numbers

Every line number in a finding (ReportFindings `line`, `file:line` links, PR comments) must be the line in the **new version of the file**, never the line in the diff output or in a saved diff/tool-result file. A diff printed with `cat -n` or the Read tool is numbered by diff line, and those numbers are wrong for findings.

- Before reporting, look up each line in the file itself: `git show <head-ref>:<path> | grep -n '<snippet>'` for a PR branch, or `grep -n` on the working tree when the change is checked out locally.
- Or work out the number from the hunk header: `@@ -a,b +c,d @@` means the first line after it is new-file line `c`. Count only context (` `) and added (`+`) lines after that, not removed (`-`) lines.

## Review against the latest target branch

Review every PR or branch against the **current tip of its target branch**, not the merge base it was cut from. A three-dot diff (`origin/main...<head>`) only shows what the PR changed. It hides everything the target has gained since, such as a changed function signature, a new enum consumer or a moved line, so the PR can look clean and still break once merged.

- Run `git fetch origin` right before the review, and again before reporting if the review took a while. Get the target from `gh pr view <n> --json baseRefName,headRefOid`; never trust a local `main` or an `origin/<base>` fetched earlier in the session.
- Keep the three-dot diff as the scope of what to read, then check it against the fresh tip:
  - `git log --oneline <merge-base>..origin/<base>` lists what landed since the PR branched. Read those commits for anything the PR's code calls, extends or iterates over.
  - `git merge-tree --write-tree --name-only origin/<base> <head>` reports conflicts.
  - When running tests, run them on the merge result (`git merge --no-commit origin/<base>` in a throwaway worktree), not on the PR head alone.
- A problem that only exists once the target is merged in is a real finding. Report it, and say that it comes from the target branch.

## Verdict buttons

After `/code-review <PR number>` on someone else's PR, and after every re-review the watch below triggers, let the user post their verdict with one click. Skip this for their own PRs (GitHub won't let them approve those): check `gh pr view <n> --json author --jq .author.login` against `gh api user --jq .login`.

- Report the findings as usual first. Then sort them into **blocking** (correctness, security, data loss, a broken contract or migration: anything that must change before merge) and **non-blocking** (nits, naming, small cleanups, follow-up ideas).
- Then call `AskUserQuestion` (header `Verdict`) with exactly these three options, recommended one first and marked `(Recommended)`. Put the full review body each option would post in its `preview`, so the user can see it before clicking:
  - **Approve**: no findings, or nothing worth saying. The body is empty or one line.
  - **Approve with minor comments**: only non-blocking findings. The body lists them, and each one also goes in as an inline comment.
  - **Request changes**: the body always has a `**Blocking**` section and a `**Non-blocking**` section, in that order, with `None.` under a section that has nothing. Inline comments start with `Blocking:` or `Non-blocking:`.

  Recommend Request changes when anything is blocking, Approve with minor comments when only non-blocking findings exist, and Approve when there's nothing. All three options are always offered, whatever the recommendation.
- The click is the user's approval to post that review exactly as previewed. Post it as **one** GitHub review: `gh api repos/<owner>/<repo>/pulls/<n>/reviews` with `event` set to `APPROVE` or `REQUEST_CHANGES` (`COMMENT` is not used), `commit_id` set to the reviewed `headRefOid`, the body, and the inline `comments` (path, new-file `line`, `side: RIGHT`). Then report what was posted, with a link to it.
- If the user answers "Other", do what they say: edit the drafts, post nothing, or something else. Never post anything they didn't pick.
- The review body and comments are plain review text in the user's voice. No AI attribution, footers or "Generated by" lines.

## Follow someone else's PR

After `/code-review <PR number>` finishes on someone else's PR (same author check as above) and the review raised findings, start watching it for pushes. Skip this for the user's own PRs, for a review with no findings, and for reviews of local changes, branches or paths.

- Save the PR's `headRefOid` as the last reviewed commit, in a file in the session scratchpad named after the repo and PR.
- Watch silently: only message the user when something actually changed. Don't use `CronCreate` or `/loop`, because every tick is a turn, and a turn that only says "nothing changed" is noise. Instead, start a `Bash` command with `run_in_background: true` that runs exactly `bash "$SC/watch-pr.sh" <owner/repo> <n> <saved-sha>`. It checks every 15 minutes, retries failed `gh` calls, and exits only when the PR changes, so its exit is the only notification. Don't write your own loop: the Bash tool's shell may be zsh, which doesn't word-split unquoted variables, and hand-written loops have exited early because of it.
- When it exits, it prints one line. `MERGED <sha>` or `CLOSED <sha>` means the PR is no longer open: report that and stop watching. `PUSHED <new-sha>` means new commits landed: re-run `/code-review <n>` (covering the new commits and the whole PR against the fresh target tip), report the findings, save the new SHA and start a new background watch. If that review raised no findings, stop and say the watch has ended.
- Never turn on automatic CI or comment fixing (such as the desktop app's Auto-fix) for these PRs: they belong to someone else.
- One watch per PR: if a watch for that PR is already running in this session, keep it rather than adding another.
- Tell the user once that the watch has started and that it ends with the session.
