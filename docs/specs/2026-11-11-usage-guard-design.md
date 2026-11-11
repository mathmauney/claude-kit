# usage-guard: design

A plugin that keeps desktop-app Code sessions from running into the plan's usage limits mid-task, and from spending extra-usage credits. It is time-aware: what matters is whether usage will reach the limit before the window resets, not a fixed percentage.

## Rule

For every limit window that `get_usage` reports (5-hour, weekly, any per-model weekly):

- `elapsed = window length − time until reset` (5-hour = 300 min; any label starting "Weekly" = 7 days).
- `avg_rate = used% / elapsed`.
- `recent_rate = (used% now − used% then) / (now − then)`, using the oldest saved reading of the same window (same `resetsAt`) taken 10–60 minutes ago. Absent when no such reading exists. (`percentUsed` is a whole number, so readings closer than 10 minutes apart are too coarse to use.)
- `rate = max(avg_rate, recent_rate)`.
- `projected = used% + rate × time until reset`.

Verdict per window, worst one wins:

| Verdict | When | Session does |
| --- | --- | --- |
| `stop` | `used% ≥ 99` | Stops now and asks the user before any more work. |
| `wrap-up` | `projected ≥ 100` and `used% ≥ 80` (heavy use early in a window is fine) | Finishes the current step, leaves the work in a clean state (saved, tests run, committed if the user had asked for commits), then asks before starting anything new. Names the window and when it resets. |
| `go` | otherwise | Carries on. |

If `extraUsage.enabled` is true, a `stop` message says that continuing would spend credits. With extra usage off (the current setting), reaching 100% just halts work until reset, so the guard is about not being cut off mid-change.

If the plan status is not `ok` (`unavailable`, `not_applicable`), the verdict is `unknown`: the session carries on and says once that usage couldn't be read.

Examples: 90% with 5 min left of the 5-hour window at 18%/h → projected 91.5 → `go`. 99.5% with 5 min left → `stop`. Weekly at 80% with 12 h left at the week's average pace → projected ≈ 86 → `go`.

## Components

`plugins/usage-guard/` in claude-kit:

- `.claude-plugin/plugin.json`: manifest.
- `scripts/pace.py`: the rule, standard library only, Python 3.7+.
  - `pace.py check`: reads `get_usage` JSON on stdin, appends a timestamped reading per window to the state file, prints one line: `VERDICT: reason` (e.g. `wrap-up: 5-hour window projected 112% before reset in 2h 10m (now 71%)`).
  - `pace.py remind`: run by the hook. Prints nothing if the last `check` was under 15 minutes ago and was a comfortable `go`: every window either below 70% used or projected below 85%. Otherwise prints the reminder to check usage.
- State file `~/.claude/usage-guard/state.json`: the last check (time, verdict, max projected) and readings from the last 8 days, capped at 500.
- `hooks/hooks.json`: `UserPromptSubmit` runs `pace.py remind`; its output reaches Claude as context.
- `skills/usage-guard/SKILL.md`: when reminded, or before a large step (spawning agents, a long run, a wide refactor), call `mcp__ccd_session_mgmt__get_usage`, pipe the `plan` part to `pace.py check`, and act on the verdict as in the table.
- Marketplace entry and a README row.

## Limits

- Desktop app only: `get_usage` is an app tool. In the terminal CLI, the reminder fires but there is nothing to check; a status-line source can be added later.
- Relies on Claude following the skill; hooks cannot read usage, so nothing enforces it.
- Usage from other sessions counts toward the same windows and shows up in the recent rate. That is correct: it is the account's pace.

## Testing

Unit tests for `pace.py` with fixed clocks and fake readings: the three examples above, a high recent rate overriding a low average, no recent reading, the 15-minute suppression in `remind`, `unavailable` status, and extra usage turned on. Then install it from the local marketplace and confirm a fresh desktop session gets the reminder and runs a check.
