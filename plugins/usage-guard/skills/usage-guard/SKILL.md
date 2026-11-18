---
name: usage-guard
description: Use when a "usage-guard:" reminder appears, and before any large step (spawning subagents or sessions, long test or build runs, wide refactors) - checks plan usage limits and decides whether to keep going, wrap up, or stop before a window runs out.
---

# usage-guard

The user's work is rarely urgent enough to justify running into a usage limit mid-change, or spending extra-usage credits. Pace against the limits. Don't do it by fixed percentages: what counts is whether usage will hit the limit before the window resets.

## Check

1. Call `mcp__ccd_session_mgmt__get_usage` (load it with ToolSearch `select:mcp__ccd_session_mgmt__get_usage` if it is deferred).
2. Pipe the result to the command named in the reminder (`scripts/pace.py` in this plugin, run by the reminder's Python):

   ```bash
   "<python>" "<path>/pace.py" check <<'EOF'
   <the get_usage JSON, or just its "plan" object>
   EOF
   ```

3. It prints one line, `<verdict>: <reason>`. Act on it:

| Verdict | Do |
| --- | --- |
| `go` | Carry on. Don't mention it. |
| `wrap-up` | Finish the step you are on and leave the work clean: files saved, tests run, nothing half-edited. Commit only if the user already asked for commits. Then stop and tell the user the reason line, and ask before starting anything new. |
| `stop` | Stop now, mid-step if needed, leaving files consistent. Tell the user the reason line and ask before doing anything else. If it says credits, say plainly that continuing will spend extra-usage money. |
| `unknown` | Carry on. Mention once that usage couldn't be read. |

The user's answer overrides the verdict for the rest of that request ("keep going" means keep going). Check again when the next reminder arrives.

## When get_usage is missing

Outside the desktop app (terminal CLI), there is no `get_usage` tool. Skip the check silently.

## Don't

- Don't run checks more often than the reminders and big steps call for. The check costs usage too.
- Don't round the verdict in either direction: a `go` at 95% with 3 minutes left is still `go`.
