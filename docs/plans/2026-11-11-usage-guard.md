# usage-guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A claude-kit plugin that has desktop-app sessions check plan usage and decide go / wrap-up / stop based on projected usage at each window's reset.

**Architecture:** `pace.py` holds all the math and state (stdlib only). A `UserPromptSubmit` hook runs `pace.py remind`, which prints a reminder unless a recent check was comfortably `go`. A skill tells Claude to call `get_usage`, pipe the result to `pace.py check`, and act on the verdict.

**Tech Stack:** Python 3.7+ standard library, `unittest`; Claude Code plugin manifest, hooks.json, SKILL.md.

**Spec:** `docs/specs/2026-11-11-usage-guard-design.md`

## Global Constraints

- Python 3.7 compatible, standard library only (this computer has 3.7.4).
- Thresholds: stop at `used ≥ 99`, wrap-up at `projected ≥ 100`; recent-rate readings 10–60 min old; quiet period 15 min after a `go` with every window projected below 85.
- Window lengths: label starting `5-hour` = 300 min; label starting `Weekly` = 7 days.
- State at `~/.claude/usage-guard/state.json`, overridable with `USAGE_GUARD_HOME`; readings kept 8 days, at most 500.
- Output of `check`: one line, `<verdict>: <reason>`.

---

### Task 1: pace.py rule and state

**Files:**
- Create: `plugins/usage-guard/scripts/pace.py`
- Test: `plugins/usage-guard/tests/test_pace.py`

**Interfaces:**
- Produces: `evaluate(plan: dict, readings: list, now: float) -> dict` with keys `verdict`, `reason`, `max_projected`, `windows`; `remind_text(state: dict, now: float, script: str) -> str` (empty string = stay quiet); CLI `pace.py check` (stdin = get_usage JSON or its `plan` part) and `pace.py remind`.

- [ ] **Step 1: Write failing tests** covering: 90% with 5 min left of the 5-hour window → go; 99.5% → stop; weekly 80% with 12 h left at the week's average pace → go (≈86); a fast recent rate overriding a slow average → wrap-up; no recent reading → average only; status `unavailable` → unknown; extra usage on → stop reason mentions credits; `remind` quiet within 15 min of a comfortable go, loud after 15 min or after a wrap-up; `check` CLI appends readings and records the last check.
- [ ] **Step 2: Run** `python -m unittest discover -s plugins/usage-guard/tests -v` → fails (module missing).
- [ ] **Step 3: Implement `pace.py`** per the spec's Rule section.
- [ ] **Step 4: Run the tests again** → all pass.

### Task 2: Plugin wiring

**Files:**
- Create: `plugins/usage-guard/.claude-plugin/plugin.json`, `plugins/usage-guard/hooks/hooks.json`, `plugins/usage-guard/skills/usage-guard/SKILL.md`
- Modify: `.claude-plugin/marketplace.json` (add entry), `README.md` (add table row)

- [ ] **Step 1:** Write the manifest, the `UserPromptSubmit` hook (`python "${CLAUDE_PLUGIN_ROOT}/scripts/pace.py" remind`), and the skill with the verdict table from the spec.
- [ ] **Step 2: Run** `claude plugin validate plugins/usage-guard` → passes.
- [ ] **Step 3:** Install with `claude plugin install usage-guard@claude-kit`, start a fresh desktop session, and confirm the reminder appears and a check runs.
