# local-helper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A claude-kit plugin that lets Claude Code hand bulk file reading, log triage and boilerplate writing to a local Ollama model. Only short answers with deterministic line anchors come back into Claude's context.

**Architecture:** A Python MCP server (`server/server.py`, run with `uv run --script`) exposes four tools built from small single-purpose modules: `config`, `log`, `outline`, `chunking`, `ollama`, `tools`. A stdlib-only PreToolUse hook (`hooks/gate_read.py`) denies un-ranged Reads of large text files and points Claude to the tools. A skill says when to delegate. Every tool call and gate decision is written to a JSONL usage log, and `log.py report` summarizes it.

**Tech Stack:** Python ≥3.11 for the server (PEP 723 inline deps: `mcp` FastMCP, `httpx`). Python 3.7 stdlib for `config.py`, `log.py` and `gate_read.py`. pytest. Ollama HTTP API. Claude Code plugin manifest, hooks.json and SKILL.md.

**Spec:** `docs/specs/2026-11-11-local-helper-design.md`

## Global Constraints

- All paths below are relative to the claude-kit repository root. Work on branch `local-helper`.
- Commit messages are plain imperative sentences, like the existing history. Never add a Claude/Anthropic attribution trailer.
- `server/config.py`, `server/log.py` and `hooks/gate_read.py` must be **standard library only and Python 3.7 compatible**. The hook runs under the system `python`, which is 3.7.4: no walrus, no `list[str]` / `X | None` annotations, no `match`.
- The other server modules may use Python ≥3.11. Server dependencies are exactly `mcp>=1.2,<2` and `httpx>=0.27,<1`.
- **Test command**, run from the repo root. It is called `TEST` below:
  `uv run --python 3.12 --with pytest --with "httpx>=0.27,<1" --with "mcp>=1.2,<2" pytest plugins/local-helper -q`
  Add a path or `-k` filter after `plugins/local-helper` to run a subset.
- Line ranges shown to Claude are written `L{start}–{end}` with an en dash (U+2013). Citation parsing accepts `-` or `–`.
- Config defaults (from the spec): `model` `qwen3:14b`, `strong_model` `gpt-oss:20b`, `num_ctx` 32768, `timeout_s` 120, `gate_min_lines` 350, `glob_max_files` 50, `glob_max_bytes` 2 MB, `secret_globs` `*.env`, `.env*`, `*.key`, `*.pem`, `id_*`, `*secret*`, `ollama_url` `http://localhost:11434`.
- Config file `~/.claude/local-helper.json` (override the path with `LOCAL_HELPER_CONFIG`). Env vars `LOCAL_HELPER_<KEY>`. Log at `~/.claude/local-helper/usage.jsonl` (override the folder with `LOCAL_HELPER_HOME`).
- Files matching `secret_globs` are never sent to the model. Nothing talks to any host other than `ollama_url`.

---

### Task 1: Scaffold and config

**Files:**
- Create: `plugins/local-helper/.claude-plugin/plugin.json`
- Create: `plugins/local-helper/pytest.ini`
- Create: `plugins/local-helper/tests/conftest.py`
- Create: `plugins/local-helper/server/config.py`
- Test: `plugins/local-helper/tests/test_config.py`

**Interfaces:**
- Produces: `config.DEFAULTS: dict`; `config.load(env=None) -> dict`; `config.home(env=None) -> str`; `config.config_path(env=None) -> str`; `config.resolve_model(cfg, choice=None) -> str`; `config.is_secret(path, cfg) -> bool`; `config.norm_path(path) -> str` (abspath + normcase, used as the log key everywhere).
- Produces: the autouse fixture in `conftest.py` that points `LOCAL_HELPER_HOME` and `LOCAL_HELPER_CONFIG` at a tmp dir for every test.

- [ ] **Step 1: Create the manifest, pytest.ini and conftest**

`plugins/local-helper/.claude-plugin/plugin.json`:
```json
{
  "name": "local-helper",
  "version": "0.1.0",
  "description": "Hands bulk file reading, log triage and boilerplate writing to a local Ollama model, so large files stay out of Claude's context",
  "mcpServers": {
    "local-helper": {
      "command": "uv",
      "args": ["run", "--script", "${CLAUDE_PLUGIN_ROOT}/server/server.py"]
    }
  }
}
```

`plugins/local-helper/pytest.ini`:
```ini
[pytest]
pythonpath = server hooks
testpaths = tests
markers =
    ollama: needs a running Ollama with the configured model
```

`plugins/local-helper/tests/conftest.py`:
```python
import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep every test off the real usage log and config file."""
    monkeypatch.setenv("LOCAL_HELPER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LOCAL_HELPER_CONFIG", str(tmp_path / "no-config.json"))
    monkeypatch.delenv("LOCAL_HELPER_GATE", raising=False)
```

- [ ] **Step 2: Write the failing tests**

`plugins/local-helper/tests/test_config.py`:
```python
import json

import pytest

import config


def test_defaults_when_no_file_or_env(tmp_path):
    cfg = config.load({"LOCAL_HELPER_CONFIG": str(tmp_path / "missing.json")})
    assert cfg["model"] == "qwen3:14b"
    assert cfg["strong_model"] == "gpt-oss:20b"
    assert cfg["num_ctx"] == 32768
    assert cfg["gate_min_lines"] == 350
    assert cfg["glob_max_bytes"] == 2 * 1024 * 1024
    assert cfg["ollama_url"] == "http://localhost:11434"


def test_file_overrides_defaults_and_env_overrides_file(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"model": "phi4", "num_ctx": 16384, "bogus": 1}))
    env = {
        "LOCAL_HELPER_CONFIG": str(p),
        "LOCAL_HELPER_NUM_CTX": "8192",
        "LOCAL_HELPER_SECRET_GLOBS": "*.env, *.key",
        "LOCAL_HELPER_OLLAMA_URL": "http://h:1/",
    }
    cfg = config.load(env)
    assert cfg["model"] == "phi4"
    assert cfg["num_ctx"] == 8192
    assert cfg["secret_globs"] == ["*.env", "*.key"]
    assert cfg["ollama_url"] == "http://h:1"
    assert "bogus" not in cfg


def test_bad_json_and_bad_env_fall_back(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{not json")
    cfg = config.load({"LOCAL_HELPER_CONFIG": str(p), "LOCAL_HELPER_NUM_CTX": "lots"})
    assert cfg["num_ctx"] == 32768


def test_home_and_config_path(tmp_path):
    env = {"LOCAL_HELPER_HOME": str(tmp_path / "h"), "LOCAL_HELPER_CONFIG": str(tmp_path / "c.json")}
    assert config.home(env) == str(tmp_path / "h")
    assert config.config_path(env) == str(tmp_path / "c.json")
    assert config.home({}).endswith("local-helper")
    assert config.config_path({}).endswith("local-helper.json")


def test_resolve_model():
    cfg = dict(config.DEFAULTS)
    assert config.resolve_model(cfg, None) == "qwen3:14b"
    assert config.resolve_model(cfg, "default") == "qwen3:14b"
    assert config.resolve_model(cfg, "strong") == "gpt-oss:20b"
    assert config.resolve_model(cfg, "phi4") == "phi4"


@pytest.mark.parametrize("name,secret", [
    (".env", True), (".env.local", True), ("prod.env", True), ("server.KEY", True),
    ("cert.pem", True), ("id_rsa", True), ("my_secrets.txt", True),
    ("main.py", False), ("environment.py", False),
])
def test_is_secret(name, secret):
    assert config.is_secret("/x/" + name, config.DEFAULTS) is secret


def test_norm_path_is_absolute_and_stable(tmp_path):
    import os
    assert os.path.isabs(config.norm_path("a.py"))
    assert config.norm_path(str(tmp_path / "x" / ".." / "a.py")) == config.norm_path(str(tmp_path / "a.py"))
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `TEST -k test_config`
Expected: FAIL with `ModuleNotFoundError: No module named 'config'`

- [ ] **Step 4: Implement config.py**

`plugins/local-helper/server/config.py`:
```python
"""local-helper settings: defaults <- ~/.claude/local-helper.json <- LOCAL_HELPER_* env vars.

Standard library only and Python 3.7 compatible: the Read gate hook imports it.
"""
import fnmatch
import json
import os

DEFAULTS = {
    "model": "qwen3:14b",
    "strong_model": "gpt-oss:20b",
    "num_ctx": 32768,
    "timeout_s": 120,
    "gate_min_lines": 350,
    "glob_max_files": 50,
    "glob_max_bytes": 2 * 1024 * 1024,
    "secret_globs": ["*.env", ".env*", "*.key", "*.pem", "id_*", "*secret*"],
    "ollama_url": "http://localhost:11434",
}


def config_path(env=None):
    env = os.environ if env is None else env
    return env.get("LOCAL_HELPER_CONFIG") or os.path.join(
        os.path.expanduser("~"), ".claude", "local-helper.json")


def home(env=None):
    env = os.environ if env is None else env
    return env.get("LOCAL_HELPER_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude", "local-helper")


def _cast(default, raw):
    if isinstance(default, int):
        return int(raw)
    if isinstance(default, list):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return raw


def load(env=None):
    env = os.environ if env is None else env
    cfg = dict(DEFAULTS)
    try:
        with open(config_path(env), encoding="utf-8") as f:
            data = json.load(f)
        for key, value in data.items():
            if key in DEFAULTS:
                cfg[key] = value
    except (OSError, ValueError, AttributeError):
        pass
    for key, default in DEFAULTS.items():
        raw = env.get("LOCAL_HELPER_" + key.upper())
        if raw:
            try:
                cfg[key] = _cast(default, raw)
            except ValueError:
                pass
    cfg["ollama_url"] = str(cfg["ollama_url"]).rstrip("/")
    return cfg


def resolve_model(cfg, choice=None):
    if not choice or choice == "default":
        return cfg["model"]
    if choice == "strong":
        return cfg["strong_model"]
    return choice


def is_secret(path, cfg):
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, pattern.lower()) for pattern in cfg["secret_globs"])


def norm_path(path):
    return os.path.normcase(os.path.abspath(path))
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `TEST -k test_config`
Expected: all PASS

- [ ] **Step 6: Commit**

```bash
git add plugins/local-helper
git commit -m "Scaffold local-helper and load its settings from defaults, file and env"
```

---

### Task 2: Usage log and report

**Files:**
- Create: `plugins/local-helper/server/log.py`
- Test: `plugins/local-helper/tests/test_log.py`

**Interfaces:**
- Consumes: `config.home(env)`.
- Produces: `log.log_path(env=None) -> str`; `log.append(record: dict, path=None) -> None` (adds `ts`, never raises); `log.read(path=None, since_s=None, now=None) -> list[dict]` (each record gains `_t`, epoch seconds); `log.parse_since(text) -> int`; `log.report(records) -> str`; CLI `log.py report [--since 7d]`.
- Record shapes, which Tasks 6–10 write:
  - tool: `{"kind":"tool","tool":str,"model":str,"path"?:str,"lines"?:int,"local_in":int,"local_out":int,"chunks":int,"secs":float,"est_claude_tokens_avoided":int,"ok":bool,"error"?:str}`
  - gate: `{"kind":"gate","path":str,"lines":int|None,"decision":"allow"|"deny","reason":str}`

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_log.py`:
```python
import datetime as dt
import json
import os

import pytest

import log

T0 = dt.datetime(2026, 11, 11, 12, tzinfo=dt.timezone.utc)
NOW = T0.timestamp()


def iso(offset_s):
    return (T0 + dt.timedelta(seconds=offset_s)).isoformat(timespec="seconds")


def write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_append_adds_ts_and_creates_dir(tmp_path):
    p = tmp_path / "a" / "usage.jsonl"
    log.append({"kind": "gate", "path": "x"}, str(p))
    rec = json.loads(p.read_text(encoding="utf-8"))
    assert rec["kind"] == "gate"
    assert dt.datetime.fromisoformat(rec["ts"]).tzinfo is not None


def test_append_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    log.append({"kind": "gate"}, str(blocker / "usage.jsonl"))


def test_log_path_uses_home(tmp_path):
    assert log.log_path({"LOCAL_HELPER_HOME": str(tmp_path)}) == os.path.join(str(tmp_path), "usage.jsonl")


def test_read_skips_bad_lines_and_filters_since(tmp_path):
    p = tmp_path / "u.jsonl"
    p.write_text("\n".join([
        json.dumps({"ts": iso(-3 * 86400), "kind": "gate"}),
        "not json",
        json.dumps({"kind": "gate"}),
        json.dumps({"ts": iso(-60), "kind": "tool"}),
    ]) + "\n", encoding="utf-8")
    recs = log.read(str(p), since_s=86400, now=NOW)
    assert [r["kind"] for r in recs] == ["tool"]
    assert recs[0]["_t"] == NOW - 60


def test_read_missing_file_is_empty(tmp_path):
    assert log.read(str(tmp_path / "nope.jsonl")) == []


def test_parse_since():
    assert log.parse_since("7d") == 7 * 86400
    assert log.parse_since("12h") == 12 * 3600
    with pytest.raises(ValueError):
        log.parse_since("soon")


def test_report(tmp_path):
    p = tmp_path / "u.jsonl"
    write(p, [
        {"ts": iso(0), "kind": "gate", "path": "a.py", "decision": "deny", "reason": "over_threshold"},
        {"ts": iso(30), "kind": "tool", "tool": "summarize_file", "path": "a.py", "secs": 10.0,
         "est_claude_tokens_avoided": 9000, "ok": True},
        {"ts": iso(100), "kind": "gate", "path": "b.py", "decision": "deny", "reason": "over_threshold"},
        {"ts": iso(150), "kind": "gate", "path": "b.py", "decision": "allow", "reason": "ranged"},
        {"ts": iso(200), "kind": "gate", "path": "c.py", "decision": "deny", "reason": "over_threshold"},
        {"ts": iso(500), "kind": "tool", "tool": "summarize_file", "path": "c.py", "secs": 20.0,
         "est_claude_tokens_avoided": 1000, "ok": True},
        {"ts": iso(600), "kind": "tool", "tool": "ask_local", "secs": 2.0,
         "est_claude_tokens_avoided": 0, "ok": False},
        {"ts": iso(700), "kind": "gate", "path": "d.py", "decision": "allow", "reason": "small"},
    ])
    out = log.report(log.read(str(p)))
    assert "summarize_file: 2 calls, ~10,000 Claude tokens avoided, 0 failed" in out
    assert "ask_local: 1 calls, ~0 Claude tokens avoided, 1 failed" in out
    assert "latency: median 10.0s, p90 20.0s" in out
    assert "5 reads checked, 3 denied (60%)" in out
    assert "after a deny: 1 summarize_file, 1 ranged Read, 1 neither" in out
    assert "Total: ~10,000 Claude tokens avoided" in out


def test_report_empty():
    out = log.report([])
    assert "none" in out
    assert "0 reads checked" in out
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_log`
Expected: FAIL with `ModuleNotFoundError: No module named 'log'`

- [ ] **Step 3: Implement log.py**

`plugins/local-helper/server/log.py`:
```python
"""Usage log: one JSON object per line in <home>/usage.jsonl, plus a `report` command.

Standard library only and Python 3.7 compatible: the Read gate hook imports it.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

FOLLOW_UP_S = 120


def log_path(env=None):
    return os.path.join(config.home(env), "usage.jsonl")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def append(record, path=None):
    """Append one record. Never raises: a failed log write must not break a tool or the gate."""
    path = path or log_path()
    rec = dict(record)
    rec.setdefault("ts", now_iso())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _ts(rec):
    try:
        return dt.datetime.fromisoformat(rec["ts"]).timestamp()
    except (KeyError, ValueError, TypeError):
        return None


def read(path=None, since_s=None, now=None):
    path = path or log_path()
    now = time.time() if now is None else now
    out = []
    try:
        f = open(path, encoding="utf-8")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            t = _ts(rec) if isinstance(rec, dict) else None
            if t is None or (since_s is not None and t < now - since_s):
                continue
            rec["_t"] = t
            out.append(rec)
    return out


def parse_since(text):
    m = re.fullmatch(r"(\d+)([hd])", text.strip())
    if not m:
        raise ValueError("use a number followed by h or d, e.g. 12h or 7d")
    return int(m.group(1)) * (3600 if m.group(2) == "h" else 86400)


def _pct(sorted_vals, q):
    return sorted_vals[int(round(q * (len(sorted_vals) - 1)))]


def _follow_up(deny, records):
    for r in records:
        gap = r["_t"] - deny["_t"]
        if r is deny or gap < 0 or gap > FOLLOW_UP_S or r.get("path") != deny.get("path"):
            continue
        if r.get("kind") == "tool" and r.get("tool") == "summarize_file":
            return "summarize"
        if r.get("kind") == "gate" and r.get("reason") == "ranged":
            return "ranged"
    return None


def report(records):
    tools = [r for r in records if r.get("kind") == "tool"]
    gates = [r for r in records if r.get("kind") == "gate"]
    lines = ["Tool calls"]
    by_tool = {}
    for r in tools:
        s = by_tool.setdefault(r.get("tool", "?"), {"calls": 0, "avoided": 0, "failed": 0})
        s["calls"] += 1
        s["avoided"] += int(r.get("est_claude_tokens_avoided") or 0)
        if not r.get("ok", True):
            s["failed"] += 1
    if not by_tool:
        lines.append("  none")
    for name in sorted(by_tool):
        s = by_tool[name]
        lines.append("  {}: {} calls, ~{:,} Claude tokens avoided, {} failed".format(
            name, s["calls"], s["avoided"], s["failed"]))
    secs = sorted(float(r["secs"]) for r in tools if r.get("ok", True) and r.get("secs") is not None)
    if secs:
        lines.append("  latency: median {:.1f}s, p90 {:.1f}s".format(_pct(secs, 0.5), _pct(secs, 0.9)))
    denies = [r for r in gates if r.get("decision") == "deny"]
    lines.append("Read gate")
    lines.append("  {} reads checked, {} denied ({:.0%})".format(
        len(gates), len(denies), len(denies) / len(gates) if gates else 0))
    if denies:
        outcomes = [_follow_up(d, records) for d in denies]
        summ, ranged = outcomes.count("summarize"), outcomes.count("ranged")
        lines.append("  after a deny: {} summarize_file, {} ranged Read, {} neither".format(
            summ, ranged, len(denies) - summ - ranged))
    lines.append("Total: ~{:,} Claude tokens avoided".format(sum(s["avoided"] for s in by_tool.values())))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="log.py", description="local-helper usage log")
    sub = parser.add_subparsers(dest="cmd")
    rep = sub.add_parser("report", help="summarize the usage log")
    rep.add_argument("--since", default=None, help="e.g. 12h or 7d")
    args = parser.parse_args(argv)
    if args.cmd != "report":
        parser.print_help()
        return 2
    since = parse_since(args.since) if args.since else None
    print(report(read(since_s=since)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_log`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/log.py plugins/local-helper/tests/test_log.py
git commit -m "Add the local-helper usage log and its report command"
```

---

### Task 3: Outline anchors

**Files:**
- Create: `plugins/local-helper/server/outline.py`
- Test: `plugins/local-helper/tests/test_outline.py`

**Interfaces:**
- Produces: `outline.Anchor(start:int, end:int, kind:str, name:str, depth:int)` (frozen dataclass, 1-based inclusive lines); `outline.outline(text:str, path:str) -> list[Anchor]`; `outline.top_level_starts(anchors) -> set[int]`; `outline.format_table(anchors, focus:str|None=None, limit:int=40) -> str` (rows are `L{start}–{end}  {kind} {name}`); `outline.WINDOW = 100`. Fallback windows have `kind="lines"` and `name=""`.

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_outline.py`:
```python
import outline

PY = '''import os

class Parser:
    def __init__(self):
        self.x = 1

    def parse(self, s):
        return s

def main():
    Parser().parse("x")
'''

FENCE = "`" * 3


def rows(anchors):
    return [(a.start, a.end, a.kind, a.name) for a in anchors]


def test_python_anchors_and_nesting():
    assert rows(outline.outline(PY, "m.py")) == [
        (3, 9, "class", "Parser"),
        (4, 6, "def", "__init__"),
        (7, 9, "def", "parse"),
        (10, 11, "def", "main"),
    ]


def test_js_ts():
    src = ("export async function load(url) {\n  return fetch(url);\n}\n"
           "export const add = (a, b) => a + b;\nclass Store {\n}\n")
    assert rows(outline.outline(src, "x.ts")) == [
        (1, 3, "function", "load"), (4, 4, "const", "add"), (5, 6, "class", "Store")]


def test_go():
    src = "package main\n\ntype Server struct {\n}\n\nfunc (s *Server) Start() error {\n\treturn nil\n}\n"
    assert rows(outline.outline(src, "s.go")) == [(3, 5, "type", "Server"), (6, 8, "func", "Start")]


def test_rust():
    src = "pub struct Cache {\n}\nimpl Cache {\n    pub fn get(&self) -> u8 { 0 }\n}\n"
    assert rows(outline.outline(src, "c.rs")) == [
        (1, 2, "struct", "Cache"), (3, 5, "impl", "Cache"), (4, 5, "fn", "get")]


def test_java():
    src = ("public class App {\n    private int count = 0;\n"
           "    public static void main(String[] args) {\n        System.out.println(\"hi\");\n    }\n}\n")
    assert rows(outline.outline(src, "App.java")) == [(1, 6, "class", "App"), (3, 6, "method", "main")]


def test_markdown_headings_skip_code_fences():
    src = "\n".join(["# Title", "intro", "## Install", FENCE + "bash", "# not a heading", FENCE, "## Usage"]) + "\n"
    assert rows(outline.outline(src, "README.md")) == [
        (1, 7, "heading", "Title"), (3, 6, "heading", "Install"), (7, 7, "heading", "Usage")]


def test_fallback_windows_for_unknown_types_and_no_definitions():
    assert rows(outline.outline("x\n" * 250, "data.txt")) == [
        (1, 100, "lines", ""), (101, 200, "lines", ""), (201, 250, "lines", "")]
    assert rows(outline.outline("x = 1\n" * 5, "consts.py")) == [(1, 5, "lines", "")]


def test_top_level_starts():
    assert outline.top_level_starts(outline.outline(PY, "m.py")) == {3, 10}
    assert outline.top_level_starts(outline.outline("x\n" * 5, "a.txt")) == set()


def test_format_table_rows():
    table = outline.format_table(outline.outline(PY, "m.py"))
    assert table.splitlines() == [
        "L3–9  class Parser", "L4–6  def __init__", "L7–9  def parse", "L10–11  def main"]
    assert outline.format_table(outline.outline("x\n" * 5, "a.txt")) == "L1–5  lines"


def test_format_table_trims_with_focus_first_in_file_order():
    anchors = [outline.Anchor(i * 10 + 1, i * 10 + 1 + (i % 7), "def", "fn%d" % i, 0) for i in range(60)]
    anchors.append(outline.Anchor(700, 701, "def", "load_config", 0))
    table = outline.format_table(anchors, focus="where is config loaded", limit=10)
    lines = table.splitlines()
    assert len(lines) == 11
    assert "L700–701  def load_config" in lines
    assert lines[-1] == "(51 more anchors not shown)"
    starts = [int(r.split("–")[0][1:]) for r in lines[:-1]]
    assert starts == sorted(starts)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_outline`
Expected: FAIL with `ModuleNotFoundError: No module named 'outline'`

- [ ] **Step 3: Implement outline.py**

`plugins/local-helper/server/outline.py`:
```python
"""Deterministic line anchors: definitions and headings mapped to line ranges. No model involved."""
import os
import re
from dataclasses import dataclass

WINDOW = 100


@dataclass(frozen=True)
class Anchor:
    start: int
    end: int
    kind: str
    name: str
    depth: int


_MOD = (r"(?:(?:public|private|protected|internal|static|final|abstract|override|virtual|async|"
        r"synchronized|sealed|partial)[ \t]+)")

PATTERNS = {
    "py": [r"^(?P<indent>[ \t]*)(?:async[ \t]+)?(?P<kind>def|class)[ \t]+(?P<name>\w+)"],
    "js": [
        r"^(?P<indent>[ \t]*)(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?"
        r"(?P<kind>function\*?|class)[ \t]+(?P<name>[\w$]+)",
        r"^(?P<indent>[ \t]*)(?:export[ \t]+)?(?P<kind>const)[ \t]+(?P<name>[\w$]+)[ \t]*=[ \t]*"
        r"(?:async[ \t]*)?(?:\([^)]*\)|[\w$]+)[ \t]*=>",
    ],
    "java": [
        r"^(?P<indent>[ \t]*)" + _MOD + r"*(?P<kind>class|interface|enum|record|struct)[ \t]+(?P<name>\w+)",
        r"^(?P<indent>[ \t]*)" + _MOD + r"+(?:[\w<>\[\],.?]+[ \t]+)+(?P<name>\w+)[ \t]*\((?P<kind>)[^;]*$",
    ],
    "go": [
        r"^(?P<indent>)(?P<kind>func)[ \t]+(?:\([^)]*\)[ \t]*)?(?P<name>\w+)",
        r"^(?P<indent>)(?P<kind>type)[ \t]+(?P<name>\w+)",
    ],
    "rs": [
        r"^(?P<indent>[ \t]*)(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?(?:unsafe[ \t]+)?"
        r"(?P<kind>fn|struct|enum|trait|impl|mod)\b[ \t]*(?:<[^>]*>[ \t]*)?(?P<name>[\w:]+)",
    ],
    "md": [r"^(?P<indent>#{1,6})[ \t]+(?P<name>.+?)[ \t]*#*[ \t]*$"],
}

EXT = {
    ".py": "py", ".pyi": "py",
    ".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".mjs": "js", ".cjs": "js",
    ".java": "java", ".cs": "java",
    ".go": "go", ".rs": "rs",
    ".md": "md", ".markdown": "md",
}

_COMPILED = {lang: [re.compile(p) for p in pats] for lang, pats in PATTERNS.items()}


def windows(n):
    return [Anchor(s, min(s + WINDOW - 1, n), "lines", "", 0) for s in range(1, n + 1, WINDOW)]


def outline(text, path):
    lines = text.splitlines()
    n = len(lines)
    lang = EXT.get(os.path.splitext(path)[1].lower())
    found = []
    if lang:
        in_fence = False
        for i, line in enumerate(lines, 1):
            if lang == "md" and line.lstrip().startswith(("`" * 3, "~~~")):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for rx in _COMPILED[lang]:
                m = rx.match(line)
                if m:
                    indent = m.group("indent")
                    depth = len(indent) if lang == "md" else len(indent.expandtabs(4))
                    kind = "heading" if lang == "md" else (m.groupdict().get("kind") or "method")
                    found.append((i, depth, kind, m.group("name").strip()))
                    break
    if not found:
        return windows(n)
    anchors = []
    for k, (start, depth, kind, name) in enumerate(found):
        end = n
        for start2, depth2, _, _ in found[k + 1:]:
            if depth2 <= depth:
                end = start2 - 1
                break
        anchors.append(Anchor(start, end, kind, name, depth))
    return anchors


def top_level_starts(anchors):
    real = [a for a in anchors if a.kind != "lines"]
    if not real:
        return set()
    top = min(a.depth for a in real)
    return {a.start for a in real if a.depth == top}


def format_table(anchors, focus=None, limit=40):
    chosen = list(anchors)
    if len(chosen) > limit:
        words = [w for w in re.findall(r"[a-z0-9]+", (focus or "").lower()) if len(w) >= 3]
        hits = [a for a in anchors if any(w in a.name.lower() for w in words)]
        hit_set = set(hits)
        rest = sorted((a for a in anchors if a not in hit_set), key=lambda a: a.end - a.start, reverse=True)
        chosen = sorted((hits + rest)[:limit], key=lambda a: a.start)
    rows = [f"L{a.start}–{a.end}  {a.kind} {a.name}".rstrip() for a in chosen]
    if len(anchors) > limit:
        rows.append(f"({len(anchors) - limit} more anchors not shown)")
    return "\n".join(rows)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_outline`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/outline.py plugins/local-helper/tests/test_outline.py
git commit -m "Add deterministic line anchors for local-helper results"
```

---

### Task 4: Chunking

**Files:**
- Create: `plugins/local-helper/server/chunking.py`
- Test: `plugins/local-helper/tests/test_chunking.py`

**Interfaces:**
- Produces: `chunking.CHARS_PER_TOKEN = 3.5`; `chunking.est_tokens(chars:int) -> int`; `chunking.budget(num_ctx:int) -> int` (= `int(0.7 × num_ctx)`); `chunking.Chunk(start:int, end:int, lines:tuple)` with `.numbered() -> str` (each line `f"{n:>5}| {line}"`) and `.chars -> int`; `chunking.chunk_lines(lines:list[str], budget_tokens:int, boundaries=frozenset()) -> list[Chunk]`. `boundaries` holds 1-based line numbers where a new chunk may start (top-level definition starts).

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_chunking.py`:
```python
import chunking


def lines_of(n, width=10):
    return ["%0*d" % (width, i) for i in range(1, n + 1)]  # each line is `width` chars


def spans(chunks):
    return [(c.start, c.end) for c in chunks]


def test_estimates():
    assert chunking.est_tokens(7) == 2
    assert chunking.est_tokens(8) == 3
    assert chunking.budget(32768) == 22937


def test_single_chunk_when_it_fits():
    assert spans(chunking.chunk_lines(lines_of(10), budget_tokens=1000)) == [(1, 10)]


def test_empty_input_has_no_chunks():
    assert chunking.chunk_lines([], budget_tokens=1000) == []


def test_chunks_respect_budget_and_cover_every_line():
    lines = lines_of(1000)
    chunks = chunking.chunk_lines(lines, budget_tokens=500)  # 1750 chars; 18 per numbered line
    assert chunks[0].start == 1 and chunks[-1].end == 1000
    for a, b in zip(chunks, chunks[1:]):
        assert b.start == a.end + 1
    assert all(c.chars <= 1750 for c in chunks)
    assert [line for c in chunks for line in c.lines] == lines


def test_hard_cut_when_no_boundary_or_blank():
    assert spans(chunking.chunk_lines(lines_of(100), budget_tokens=500)) == [(1, 97), (98, 100)]


def test_prefers_blank_line():
    lines = lines_of(100)
    lines[59] = ""  # line 60 is blank, so line 61 may start a chunk
    assert chunking.chunk_lines(lines, budget_tokens=500)[0].end == 60


def test_prefers_boundary_over_blank_line():
    lines = lines_of(100)
    lines[59] = ""
    assert chunking.chunk_lines(lines, budget_tokens=500, boundaries={70})[0].end == 69


def test_overlong_line_is_clipped():
    chunks = chunking.chunk_lines(["x" * 10000], budget_tokens=100)
    assert len(chunks) == 1
    assert chunks[0].chars <= 350
    assert chunks[0].lines[0].endswith("…[line truncated]")


def test_numbered():
    assert chunking.Chunk(9, 10, ("a", "b")).numbered() == "    9| a\n   10| b"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_chunking`
Expected: FAIL with `ModuleNotFoundError: No module named 'chunking'`

- [ ] **Step 3: Implement chunking.py**

`plugins/local-helper/server/chunking.py`:
```python
"""Split text into model-sized chunks on line boundaries, each labelled with its line range."""
import math
from dataclasses import dataclass

CHARS_PER_TOKEN = 3.5
PREFIX = 7  # width of the "NNNNN| " line-number prefix
CLIP_NOTE = " …[line truncated]"


def est_tokens(chars):
    return int(math.ceil(chars / CHARS_PER_TOKEN))


def budget(num_ctx):
    return int(num_ctx * 0.7)


@dataclass(frozen=True)
class Chunk:
    start: int
    end: int
    lines: tuple

    def numbered(self):
        return "\n".join(f"{n:>5}| {line}" for n, line in enumerate(self.lines, self.start))

    @property
    def chars(self):
        return sum(len(line) + PREFIX + 1 for line in self.lines)


def _clip(line, max_chars):
    if len(line) + PREFIX + 1 <= max_chars:
        return line
    return line[:max(max_chars - PREFIX - 1 - len(CLIP_NOTE), 0)] + CLIP_NOTE


def _cut(start, i, lines, boundaries):
    """Pick where the next chunk starts, given that line i no longer fits in the chunk starting at `start`."""
    floor = start + max(1, (i - start) // 2)
    for c in range(i, floor - 1, -1):
        if c in boundaries:
            return c
    for c in range(i, floor - 1, -1):
        if lines[c - 2].strip() == "":
            return c
    return i


def chunk_lines(lines, budget_tokens, boundaries=frozenset()):
    max_chars = int(budget_tokens * CHARS_PER_TOKEN)
    clipped = [_clip(line, max_chars) for line in lines]
    sizes = [len(line) + PREFIX + 1 for line in clipped]
    chunks, start, total = [], 1, 0
    for i in range(1, len(clipped) + 1):
        while total + sizes[i - 1] > max_chars and i > start:
            cut = _cut(start, i, clipped, boundaries)
            chunks.append(Chunk(start, cut - 1, tuple(clipped[start - 1:cut - 1])))
            start = cut
            total = sum(sizes[start - 1:i - 1])
        total += sizes[i - 1]
    if clipped:
        chunks.append(Chunk(start, len(clipped), tuple(clipped[start - 1:])))
    return chunks
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_chunking`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/chunking.py plugins/local-helper/tests/test_chunking.py
git commit -m "Add budget-sized line chunking for local-helper"
```

---

### Task 5: Ollama client

**Files:**
- Create: `plugins/local-helper/server/ollama.py`
- Test: `plugins/local-helper/tests/test_ollama.py`

**Interfaces:**
- Produces: `ollama.LocalModelError(Exception)`; `ollama.Reply(text:str, model:str, prompt_tokens:int, output_tokens:int, secs:float)` (dataclass); `ollama.chat(model, system, prompt, *, num_ctx, timeout, url, client=None) -> Reply`. It strips `<think>…</think>` and appends `\n/no_think` to the system prompt for models whose name starts with `qwen`.

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_ollama.py`:
```python
import json

import httpx
import pytest

import ollama


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def call(handler, model="qwen3:14b"):
    return ollama.chat(model, "sys", "hi", num_ctx=4096, timeout=5, url="http://x:1", client=client_for(handler))


def test_chat_sends_request_and_parses_reply():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"message": {"content": "<think>\n</think>\n\nhello"},
                                         "prompt_eval_count": 120, "eval_count": 7})

    reply = call(handler)
    assert reply.text == "hello"
    assert (reply.prompt_tokens, reply.output_tokens, reply.model) == (120, 7, "qwen3:14b")
    assert seen["url"] == "http://x:1/api/chat"
    assert seen["body"]["stream"] is False
    assert seen["body"]["options"] == {"num_ctx": 4096}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys\n/no_think"}
    assert seen["body"]["messages"][1] == {"role": "user", "content": "hi"}


def test_no_think_only_for_qwen():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"message": {"content": "ok"}})

    reply = call(handler, model="gpt-oss:20b")
    assert seen["body"]["messages"][0]["content"] == "sys"
    assert (reply.prompt_tokens, reply.output_tokens) == (0, 0)


def test_http_error_raises():
    with pytest.raises(ollama.LocalModelError, match="HTTP 500"):
        call(lambda req: httpx.Response(500, text="model not found"))


def test_unreachable_raises():
    def handler(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(ollama.LocalModelError, match="cannot reach Ollama"):
        call(handler)


def test_timeout_raises():
    def handler(req):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ollama.LocalModelError, match="timed out"):
        call(handler)


def test_bad_reply_raises():
    with pytest.raises(ollama.LocalModelError, match="unexpected reply"):
        call(lambda req: httpx.Response(200, content=b"nope"))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_ollama`
Expected: FAIL with `ModuleNotFoundError: No module named 'ollama'`

- [ ] **Step 3: Implement ollama.py**

`plugins/local-helper/server/ollama.py`:
```python
"""One non-streaming chat call to Ollama's /api/chat."""
import re
import time
from dataclasses import dataclass

import httpx

THINK = re.compile(r"<think>.*?</think>", re.S)


class LocalModelError(Exception):
    """Ollama was unreachable, timed out, or replied with an error."""


@dataclass
class Reply:
    text: str
    model: str
    prompt_tokens: int
    output_tokens: int
    secs: float


def chat(model, system, prompt, *, num_ctx, timeout, url, client=None):
    if model.lower().startswith("qwen"):
        system = system + "\n/no_think"
    body = {
        "model": model,
        "stream": False,
        "options": {"num_ctx": num_ctx},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    t0 = time.monotonic()
    try:
        resp = client.post(f"{url}/api/chat", json=body, timeout=timeout)
    except httpx.TimeoutException as e:
        raise LocalModelError(f"timed out after {timeout}s") from e
    except httpx.HTTPError as e:
        raise LocalModelError(f"cannot reach Ollama at {url} ({e.__class__.__name__})") from e
    finally:
        if own:
            client.close()
    if resp.status_code >= 400:
        raise LocalModelError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        data = resp.json()
        text = data["message"]["content"]
    except (ValueError, KeyError, TypeError) as e:
        raise LocalModelError("unexpected reply from Ollama") from e
    return Reply(
        text=THINK.sub("", text).strip(),
        model=model,
        prompt_tokens=int(data.get("prompt_eval_count") or 0),
        output_tokens=int(data.get("eval_count") or 0),
        secs=round(time.monotonic() - t0, 2),
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_ollama`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/ollama.py plugins/local-helper/tests/test_ollama.py
git commit -m "Add the Ollama chat client for local-helper"
```

---

### Task 6: Tool core and summarize_file

**Files:**
- Create: `plugins/local-helper/server/tools.py`
- Create: `plugins/local-helper/tests/fakes.py`
- Test: `plugins/local-helper/tests/test_summarize.py`

**Interfaces:**
- Consumes: `config.*`, `log.append`, `outline.outline/top_level_starts/format_table`, `chunking.*`, `ollama.chat/Reply/LocalModelError`.
- Produces (used by Tasks 7–9):
  - `tools.Ctx(cfg:dict, chat:Callable[[model, system, prompt, num_ctx], Reply], log:Callable[[dict], None])`; `tools.make_ctx(cfg) -> Ctx`
  - `tools.Stats(model)` with `.add(reply)`, `.footer() -> str`, `.warnings: list[str]`, `.local_in`, `.local_out`, `.calls`, `.secs`
  - `tools.Source(label:str, lines:list[str], boundaries:frozenset)`; `tools.Refusal(Exception)`
  - `tools.display(path) -> str`; `tools.read_text(path, cfg) -> str`; `tools.file_source(path, text) -> Source`
  - `tools.run_question(ctx, stats, question, sources, max_words) -> (answer:str, gaps:list[str])`
  - `tools._call(ctx, stats, prompt, strict, system=SYSTEM) -> str`; `tools._compose(answer, stats, gaps, *tail) -> str`; `tools._guard(ctx, rec, stats, hint, work) -> str`
  - constants `tools.SYSTEM`, `tools.GENERAL`, `tools.READ_HINT`
  - `tools.summarize_file(ctx, path, focus=None, model=None, max_words=250) -> str`
- Produces in `tests/fakes.py`: `FakeChat(replies=None, prompt_tokens=100, fail_on=())`, where `prompt_tokens` may be an int or a per-call list whose last value repeats; `make(cfg_over=None, **fake) -> (ctx, fake_chat, logged)`.

- [ ] **Step 1: Write the test helpers**

`plugins/local-helper/tests/fakes.py`:
```python
import config
import ollama
import tools


class FakeChat:
    """Stands in for ollama.chat: records prompts and returns canned replies."""

    def __init__(self, replies=None, prompt_tokens=100, fail_on=()):
        self.calls = []
        self.replies = list(replies or [])
        self.prompt_tokens = prompt_tokens
        self.fail_on = set(fail_on)

    def __call__(self, model, system, prompt, num_ctx):
        n = len(self.calls)
        self.calls.append({"model": model, "system": system, "prompt": prompt, "num_ctx": num_ctx})
        if n in self.fail_on:
            raise ollama.LocalModelError("boom")
        pt = self.prompt_tokens
        if isinstance(pt, list):
            pt = pt[min(n, len(pt) - 1)]
        text = self.replies[n] if n < len(self.replies) else "answer %d" % n
        return ollama.Reply(text, model, pt, 10, 1.5)


def make(cfg_over=None, **fake):
    cfg = dict(config.DEFAULTS)
    cfg.update(cfg_over or {})
    logged = []
    chat = FakeChat(**fake)
    return tools.Ctx(cfg, chat, logged.append), chat, logged
```

- [ ] **Step 2: Write the failing tests**

`plugins/local-helper/tests/test_summarize.py`:
```python
import config
import tools
from fakes import make

PY = '''import os

class Parser:
    def __init__(self):
        self.x = 1

    def parse(self, s):
        return s

def main():
    Parser().parse("x")
'''


def big_file(tmp_path):
    f = tmp_path / "big.py"
    f.write_text("".join("def f%d():\n    return %d\n\n" % (i, i) for i in range(600)))
    return f


def test_small_file_single_call(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    ctx, chat, logged = make(replies=["Parses things."])
    out = tools.summarize_file(ctx, str(f), focus="how does parsing work")
    assert len(chat.calls) == 1
    call = chat.calls[0]
    assert call["model"] == "qwen3:14b" and call["system"] == tools.SYSTEM
    assert "    7|     def parse(self, s):" in call["prompt"]
    assert "how does parsing work" in call["prompt"]
    assert out.startswith("Parses things.")
    assert "L3–9  class Parser" in out
    assert "Read with offset/limit before editing." in out
    assert out.endswith("[local qwen3:14b · 100 tok in → 10 out · 1.5s]")
    rec = logged[-1]
    assert rec["kind"] == "tool" and rec["tool"] == "summarize_file" and rec["ok"] is True
    assert rec["lines"] == 11 and rec["chunks"] == 1 and rec["local_in"] == 100
    assert rec["path"] == config.norm_path(str(f))


def test_strong_model(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    ctx, chat, _ = make()
    tools.summarize_file(ctx, str(f), model="strong")
    assert chat.calls[0]["model"] == "gpt-oss:20b"


def test_map_reduce_on_large_file(tmp_path):
    f = big_file(tmp_path)
    ctx, chat, logged = make({"num_ctx": 2048})
    out = tools.summarize_file(ctx, str(f))
    assert len(chat.calls) > 2
    assert "This is one part of a larger input" in chat.calls[0]["prompt"]
    assert "Notes from consecutive parts" in chat.calls[-1]["prompt"]
    assert out.startswith("answer %d" % (len(chat.calls) - 1))
    assert logged[-1]["chunks"] == len(chat.calls)
    assert logged[-1]["est_claude_tokens_avoided"] > 0


def test_partial_failure_reports_gap(tmp_path):
    f = big_file(tmp_path)
    ctx, _, logged = make({"num_ctx": 2048}, fail_on={1})
    out = tools.summarize_file(ctx, str(f))
    assert "⚠ not summarized (local model failed): " in out
    assert "big.py L" in out
    assert logged[-1]["ok"] is True


def test_all_chunks_failing_is_unavailable(tmp_path):
    f = big_file(tmp_path)
    ctx, _, logged = make({"num_ctx": 2048}, fail_on=set(range(1000)))
    out = tools.summarize_file(ctx, str(f))
    assert out.startswith("local model unavailable (every chunk failed). Read the file with offset/limit instead.")
    assert logged[-1]["ok"] is False


def test_truncation_retries_with_smaller_chunks(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    ctx, chat, _ = make(prompt_tokens=[32000, 100])
    out = tools.summarize_file(ctx, str(f))
    assert len(chat.calls) == 2
    assert out.startswith("answer 1")
    assert "⚠ input was too large for one call; retried with smaller chunks" in out


def test_truncation_twice_warns(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    ctx, chat, _ = make(prompt_tokens=[32000])
    out = tools.summarize_file(ctx, str(f))
    assert len(chat.calls) == 2
    assert "⚠ the local model may have cut off part of the input" in out


def test_unavailable_model(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    ctx, _, logged = make(fail_on={0})
    out = tools.summarize_file(ctx, str(f))
    assert out == "local model unavailable (boom). Read the file with offset/limit instead."
    assert logged[-1]["ok"] is False and logged[-1]["error"] == "boom"


def test_refusals_make_no_model_call(tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("TOKEN=x\n")
    binary = tmp_path / "blob.py"
    binary.write_bytes(b"\0abc")
    for path, needle in [(secret, "secret pattern"), (binary, "looks binary"),
                         (tmp_path / "missing.py", "no such file")]:
        ctx, chat, logged = make()
        out = tools.summarize_file(ctx, str(path))
        assert out.startswith("local-helper refused: ") and needle in out
        assert chat.calls == []
        assert logged[-1]["ok"] is False and logged[-1]["error"] == "refused"


def test_empty_file(tmp_path):
    f = tmp_path / "empty.py"
    f.write_text("")
    ctx, chat, logged = make()
    out = tools.summarize_file(ctx, str(f))
    assert out.endswith("empty.py is empty.")
    assert chat.calls == [] and logged[-1]["ok"] is True
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `TEST -k test_summarize`
Expected: FAIL with `ModuleNotFoundError: No module named 'tools'`

- [ ] **Step 4: Implement tools.py (core and summarize_file)**

`plugins/local-helper/server/tools.py`:
```python
"""The local-helper tools. Each returns text for Claude and never raises."""
import os
from dataclasses import dataclass, field
from typing import Callable

import chunking
import config
import log as usage_log
import ollama
import outline

SYSTEM = ("You help a coding agent by reading files it has not opened. Be concrete: name the functions, "
          "classes, settings and errors involved. When you refer to the text, cite it as path:Lstart–end "
          "using the line numbers shown. Never invent content that is not in the text.")
GENERAL = "You are a concise, careful assistant helping a coding agent."
READ_HINT = "Read the file with offset/limit instead."


class Refusal(Exception):
    """A request the tool declines before any model call."""


class _Overflow(Exception):
    """Ollama reported a prompt close to num_ctx, so input was probably cut off."""


@dataclass
class Ctx:
    cfg: dict
    chat: Callable  # chat(model, system, prompt, num_ctx) -> ollama.Reply
    log: Callable   # log(record: dict) -> None


def make_ctx(cfg):
    def chat(model, system, prompt, num_ctx):
        return ollama.chat(model, system, prompt, num_ctx=num_ctx,
                           timeout=cfg["timeout_s"], url=cfg["ollama_url"])
    return Ctx(cfg=cfg, chat=chat, log=usage_log.append)


@dataclass
class Stats:
    model: str
    local_in: int = 0
    local_out: int = 0
    calls: int = 0
    secs: float = 0.0
    warnings: list = field(default_factory=list)

    def add(self, reply):
        self.local_in += reply.prompt_tokens
        self.local_out += reply.output_tokens
        self.calls += 1
        self.secs += reply.secs

    def footer(self):
        return f"[local {self.model} · {self.local_in:,} tok in → {self.local_out:,} out · {self.secs:.1f}s]"


@dataclass
class Source:
    label: str
    lines: list
    boundaries: frozenset = frozenset()


def display(path):
    """Path as shown to Claude: relative to the working directory when inside it, forward slashes."""
    absolute = os.path.abspath(path)
    try:
        rel = os.path.relpath(absolute)
        shown = absolute if rel.startswith("..") else rel
    except ValueError:  # different drive on Windows
        shown = absolute
    return shown.replace("\\", "/")


def read_text(path, cfg):
    if config.is_secret(path, cfg):
        raise Refusal(f"{display(path)} matches a secret pattern; it is never sent to the local model")
    if not os.path.isfile(path):
        raise Refusal(f"no such file: {path}")
    with open(path, "rb") as f:
        data = f.read()
    if b"\0" in data[:8192]:
        raise Refusal(f"{display(path)} looks binary")
    return data.decode("utf-8", errors="replace")


def file_source(path, text):
    anchors = outline.outline(text, path)
    return Source(display(path), text.splitlines(), frozenset(outline.top_level_starts(anchors)))


def _call(ctx, stats, prompt, strict, system=SYSTEM):
    num_ctx = ctx.cfg["num_ctx"]
    reply = ctx.chat(stats.model, system, prompt, num_ctx)
    stats.add(reply)
    if reply.prompt_tokens >= 0.95 * num_ctx:
        if strict:
            raise _Overflow()
        stats.warnings.append("the local model may have cut off part of the input")
    return reply.text


def _packs(sources, budget):
    """Greedily pack chunks from all sources into model calls of at most `budget` tokens."""
    max_chars = int(budget * chunking.CHARS_PER_TOKEN)
    packs, cur, size = [], [], 0
    for src in sources:
        for ch in chunking.chunk_lines(src.lines, budget, src.boundaries):
            block = f"=== {src.label} L{ch.start}–{ch.end} ===\n{ch.numbered()}"
            if cur and size + len(block) > max_chars:
                packs.append(cur)
                cur, size = [], 0
            cur.append((src.label, ch.start, ch.end, block))
            size += len(block)
    if cur:
        packs.append(cur)
    return packs


def _run(ctx, stats, question, sources, max_words, budget, strict):
    packs = _packs(sources, budget)

    def body(pack):
        return "\n\n".join(item[3] for item in pack)

    if len(packs) == 1:
        prompt = f"{body(packs[0])}\n\nQuestion: {question}\nAnswer in at most {max_words} words."
        return _call(ctx, stats, prompt, strict), []
    partials, gaps = [], []
    for pack in packs:
        span = ", ".join(f"{label} L{s}–{e}" for label, s, e, _ in pack)
        prompt = (f"{body(pack)}\n\nThis is one part of a larger input ({span}). Question: {question}\n"
                  "List what this part contributes to the answer, citing path:Lstart–end. "
                  "Say 'nothing relevant' if nothing applies. At most 150 words.")
        try:
            partials.append(f"--- {span} ---\n{_call(ctx, stats, prompt, strict)}")
        except ollama.LocalModelError:
            gaps.append(span)
    if not partials:
        raise ollama.LocalModelError("every chunk failed")
    prompt = ("Notes from consecutive parts of the input:\n\n" + "\n\n".join(partials)
              + f"\n\nQuestion: {question}\nCombine the notes into one answer of at most {max_words} words. "
              "Keep the path:Lstart–end citations.")
    return _call(ctx, stats, prompt, strict), gaps


def run_question(ctx, stats, question, sources, max_words):
    """Answer `question` over `sources`. Retries once with half-size chunks if the input was cut off."""
    budget = chunking.budget(ctx.cfg["num_ctx"])
    try:
        return _run(ctx, stats, question, sources, max_words, budget, strict=True)
    except _Overflow:
        stats.warnings.append("input was too large for one call; retried with smaller chunks")
        return _run(ctx, stats, question, sources, max_words, budget // 2, strict=False)


def _compose(answer, stats, gaps, *tail):
    warn = [f"⚠ {w}" for w in stats.warnings]
    warn += [f"⚠ not summarized (local model failed): {g}" for g in gaps]
    blocks = [answer, "\n".join(warn), *tail, stats.footer()]
    return "\n\n".join(b for b in blocks if b)


def _guard(ctx, rec, stats, hint, work):
    """Run work() -> (result, input_chars); turn refusals and model errors into text; log the call."""
    try:
        result, input_chars = work()
        ok = True
    except Refusal as e:
        rec["error"] = "refused"
        result, input_chars, ok = f"local-helper refused: {e}", 0, False
    except ollama.LocalModelError as e:
        rec["error"] = str(e)
        result, input_chars, ok = f"local model unavailable ({e}). {hint}", 0, False
    except OSError as e:
        rec["error"] = str(e)
        result, input_chars, ok = f"local-helper could not finish: {e}. {hint}", 0, False
    rec.update(model=stats.model, local_in=stats.local_in, local_out=stats.local_out, chunks=stats.calls,
               secs=round(stats.secs, 1), ok=ok,
               est_claude_tokens_avoided=max(0, chunking.est_tokens(input_chars)
                                             - chunking.est_tokens(len(result))))
    ctx.log(rec)
    return result


def summarize_file(ctx, path, focus=None, model=None, max_words=250):
    stats = Stats(config.resolve_model(ctx.cfg, model))
    rec = {"kind": "tool", "tool": "summarize_file", "path": config.norm_path(path)}

    def work():
        text = read_text(path, ctx.cfg)
        src = file_source(path, text)
        rec["lines"] = len(src.lines)
        if not src.lines:
            return f"{src.label} is empty.", 0
        question = focus or "Summarize this file: its purpose, its main parts, and anything surprising."
        answer, gaps = run_question(ctx, stats, question, [src], max_words)
        table = outline.format_table(outline.outline(text, path), focus)
        result = _compose(answer, stats, gaps,
                          f"Anchors ({src.label}, {len(src.lines)} lines):\n{table}",
                          "Read with offset/limit before editing.")
        return result, len(text)

    return _guard(ctx, rec, stats, READ_HINT, work)
```

Note: `test_empty_file` expects the result to *end with* `empty.py is empty.`. Because `_guard` returns the work result unchanged, the empty-file result has no footer, so this holds.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `TEST -k test_summarize`
Expected: all PASS

- [ ] **Step 6: Commit**

```bash
git add plugins/local-helper/server/tools.py plugins/local-helper/tests/fakes.py plugins/local-helper/tests/test_summarize.py
git commit -m "Add summarize_file with map-reduce, truncation retry and logged usage"
```

---

### Task 7: ask_files and ask_local

**Files:**
- Modify: `plugins/local-helper/server/tools.py` (add imports and the functions below)
- Test: `plugins/local-helper/tests/test_ask.py`

**Interfaces:**
- Consumes: everything Task 6 produces.
- Produces: `tools.CITE` (regex); `tools.check_citations(answer, sources) -> (answer:str, dropped:int)`; `tools.ask_files(ctx, question, paths=None, glob=None, text=None, model=None, max_words=300) -> str`; `tools.ask_local(ctx, prompt, context=None, model=None, max_words=300) -> str`.

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_ask.py`:
```python
import tools
from fakes import make


def two_files(tmp_path):
    (tmp_path / "a.py").write_text("a = 1\nb = 2\n")
    (tmp_path / "b.py").write_text("c = 3\nd = 4\ne = 5\n")
    return tmp_path


def test_check_citations():
    sources = [tools.Source("src/app.py", ["x"] * 10)]
    answer, dropped = tools.check_citations(
        "see src/app.py:L2–4, app.py:L9-12 and other.py:L1", sources)
    assert answer == "see src/app.py:L2–4, [citation removed] and [citation removed]"
    assert dropped == 2


def test_ask_files_glob_single_call_and_citation_check(tmp_path):
    two_files(tmp_path)
    ctx, chat, logged = make(replies=["In a.py:L1-2 and nowhere.py:L1-1 and b.py:L50-60"])
    out = tools.ask_files(ctx, "where is c set?", glob=str(tmp_path / "*.py"))
    assert len(chat.calls) == 1
    prompt = chat.calls[0]["prompt"]
    assert "a.py L1–2 ===" in prompt and "b.py L1–3 ===" in prompt and "where is c set?" in prompt
    assert out.startswith("In a.py:L1-2 and [citation removed] and [citation removed]")
    assert "⚠ removed 2 citation(s) that pointed outside the given text" in out
    assert logged[-1]["tool"] == "ask_files" and logged[-1]["files"] == 2


def test_ask_files_text_source():
    ctx, chat, _ = make(replies=["see text:L1-1"])
    out = tools.ask_files(ctx, "what failed?", text="ERROR x\nok\n")
    assert "=== text L1–2 ===" in chat.calls[0]["prompt"]
    assert out.startswith("see text:L1-1")
    assert "[citation removed]" not in out


def test_ask_files_needs_exactly_one_source(tmp_path):
    ctx, chat, _ = make()
    assert tools.ask_files(ctx, "q").startswith("local-helper refused: pass exactly one of")
    out = tools.ask_files(ctx, "q", paths=[str(tmp_path / "a.py")], text="x")
    assert out.startswith("local-helper refused: pass exactly one of")
    assert chat.calls == []


def test_ask_files_caps(tmp_path):
    two_files(tmp_path)
    (tmp_path / "c.py").write_text("f = 6\n")
    ctx, chat, _ = make({"glob_max_files": 2})
    assert "3 files matched (cap 2)" in tools.ask_files(ctx, "q", glob=str(tmp_path / "*.py"))
    ctx, chat, _ = make({"glob_max_bytes": 10})
    assert "bytes selected (cap 10)" in tools.ask_files(ctx, "q", glob=str(tmp_path / "*.py"))
    assert chat.calls == []


def test_ask_files_no_match(tmp_path):
    ctx, _, _ = make()
    assert tools.ask_files(ctx, "q", glob=str(tmp_path / "*.zz")) == "local-helper refused: no files matched"


def test_ask_files_skips_secrets_among_paths(tmp_path):
    two_files(tmp_path)
    (tmp_path / ".env").write_text("TOKEN=x\n")
    ctx, chat, _ = make()
    out = tools.ask_files(ctx, "q", paths=[str(tmp_path / "a.py"), str(tmp_path / ".env")])
    assert len(chat.calls) == 1
    assert "TOKEN" not in chat.calls[0]["prompt"]
    assert "skipped: " in out and ".env matches a secret pattern" in out


def test_ask_local():
    ctx, chat, logged = make(replies=["four"])
    out = tools.ask_local(ctx, "2+2?", context="arithmetic")
    call = chat.calls[0]
    assert call["system"] == tools.GENERAL
    assert "arithmetic" in call["prompt"] and "2+2?" in call["prompt"]
    assert out.startswith("four") and out.endswith("1.5s]")
    assert logged[-1]["tool"] == "ask_local" and logged[-1]["ok"] is True


def test_ask_local_refuses_oversized_input():
    ctx, chat, _ = make({"num_ctx": 100})
    out = tools.ask_local(ctx, "summarize", context="x" * 10000)
    assert out.startswith("local-helper refused: prompt and context are too large")
    assert chat.calls == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_ask`
Expected: FAIL with `AttributeError: module 'tools' has no attribute 'check_citations'`

- [ ] **Step 3: Implement**

At the top of `plugins/local-helper/server/tools.py`, extend the imports:
```python
import glob as globmod
import os
import re
from dataclasses import dataclass, field
from typing import Callable
```

Append to `plugins/local-helper/server/tools.py`:
```python
CITE = re.compile(r"(?P<path>[\w./\\-]+):L(?P<s>\d+)(?:[–-](?P<e>\d+))?")


def check_citations(answer, sources):
    """Drop citations that point outside the text the model was given."""
    extents = {src.label: len(src.lines) for src in sources}
    dropped = 0

    def fix(m):
        nonlocal dropped
        path = m.group("path").replace("\\", "/")
        s = int(m.group("s"))
        e = int(m.group("e") or s)
        for label, n in extents.items():
            if (label == path or label.endswith("/" + path)) and 1 <= s <= e <= n:
                return m.group(0)
        dropped += 1
        return "[citation removed]"

    return CITE.sub(fix, answer), dropped


def ask_files(ctx, question, paths=None, glob=None, text=None, model=None, max_words=300):
    stats = Stats(config.resolve_model(ctx.cfg, model))
    rec = {"kind": "tool", "tool": "ask_files"}

    def work():
        if len([x for x in (paths, glob, text) if x]) != 1:
            raise Refusal("pass exactly one of paths, glob or text")
        skipped = []
        if text:
            sources = [Source("text", text.splitlines())]
        else:
            if glob:
                files = sorted(p for p in set(globmod.glob(glob, recursive=True)) if os.path.isfile(p))
            else:
                files = list(paths)
            if not files:
                raise Refusal("no files matched")
            cap = ctx.cfg["glob_max_files"]
            if len(files) > cap:
                raise Refusal(f"{len(files)} files matched (cap {cap}); narrow the selection")
            total = sum(os.path.getsize(p) for p in files if os.path.isfile(p))
            if total > ctx.cfg["glob_max_bytes"]:
                raise Refusal(f"{total:,} bytes selected (cap {ctx.cfg['glob_max_bytes']:,}); narrow the selection")
            sources = []
            for p in files:
                try:
                    sources.append(file_source(p, read_text(p, ctx.cfg)))
                except Refusal as e:
                    skipped.append(str(e))
            if not sources:
                raise Refusal("nothing readable: " + "; ".join(skipped))
        rec["files"] = len(sources)
        answer, gaps = run_question(ctx, stats, question, sources, max_words)
        answer, dropped = check_citations(answer, sources)
        if dropped:
            stats.warnings.append(f"removed {dropped} citation(s) that pointed outside the given text")
        notes = "\n".join(f"skipped: {s}" for s in skipped)
        result = _compose(answer, stats, gaps, notes)
        return result, sum(len(line) + 1 for src in sources for line in src.lines)

    return _guard(ctx, rec, stats, "Read the files with offset/limit instead.", work)


def ask_local(ctx, prompt, context=None, model=None, max_words=300):
    stats = Stats(config.resolve_model(ctx.cfg, model))
    rec = {"kind": "tool", "tool": "ask_local"}

    def work():
        full = (f"{context}\n\n" if context else "") + f"{prompt}\n\nAnswer in at most {max_words} words."
        if chunking.est_tokens(len(full) + len(GENERAL)) > chunking.budget(ctx.cfg["num_ctx"]):
            raise Refusal("prompt and context are too large for one local call; use ask_files for long text")
        answer = _call(ctx, stats, full, strict=False, system=GENERAL)
        return _compose(answer, stats, []), len(context or "")

    return _guard(ctx, rec, stats, "Handle this step yourself.", work)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k "test_ask or test_summarize"`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/tools.py plugins/local-helper/tests/test_ask.py
git commit -m "Add ask_files with citation checks and ask_local"
```

---

### Task 8: write_file_draft

**Files:**
- Modify: `plugins/local-helper/server/tools.py` (add an import and the functions below)
- Test: `plugins/local-helper/tests/test_draft.py`

**Interfaces:**
- Consumes: everything Task 6 produces.
- Produces: `tools.write_file_draft(ctx, path, instructions, context_paths=None, model=None) -> str`; `tools.DRAFT_SYSTEM`; `tools._strip_fence(text) -> str`; `tools._atomic_write(path, content) -> None`.

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_draft.py`:
```python
import os

import tools
from fakes import make

FENCE = "`" * 3
CODE = "def test_x():\n    assert True\n"


def test_writes_new_file_without_returning_code(tmp_path):
    target = tmp_path / "test_x.py"
    ctx, chat, logged = make(replies=[FENCE + "python\n" + CODE + FENCE, "Tests x."])
    out = tools.write_file_draft(ctx, str(target), "a trivial test")
    assert target.read_text() == CODE
    assert "test_x.py (2 lines)." in out
    assert "Tests x." in out
    assert "L1–2  def test_x" in out
    assert "assert True" not in out
    assert len(chat.calls) == 2
    assert chat.calls[0]["system"] == tools.DRAFT_SYSTEM and "a trivial test" in chat.calls[0]["prompt"]
    assert chat.calls[1]["system"] == tools.GENERAL
    assert logged[-1]["tool"] == "write_file_draft" and logged[-1]["lines"] == 2 and logged[-1]["ok"] is True
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".local-helper-")]


def test_existing_file_gets_a_draft(tmp_path):
    target = tmp_path / "keep.py"
    target.write_text("original\n")
    ctx, _, _ = make(replies=[CODE, "desc"])
    out = tools.write_file_draft(ctx, str(target), "rewrite")
    assert target.read_text() == "original\n"
    assert (tmp_path / "keep.py.draft").read_text() == CODE
    assert "already exists, so it was left untouched" in out


def test_context_files_go_into_the_prompt(tmp_path):
    ref = tmp_path / "ref.py"
    ref.write_text("def helper():\n    pass\n")
    ctx, chat, _ = make(replies=[CODE, "desc"])
    tools.write_file_draft(ctx, str(tmp_path / "new.py"), "use helper", context_paths=[str(ref)])
    assert "ref.py ===" in chat.calls[0]["prompt"] and "def helper():" in chat.calls[0]["prompt"]


def test_refusals(tmp_path):
    ctx, chat, _ = make()
    many = [str(tmp_path / ("c%d.py" % i)) for i in range(6)]
    assert "6 context files given (cap 5)" in tools.write_file_draft(ctx, str(tmp_path / "n.py"), "x", many)
    secret = tmp_path / "prod.env"
    secret.write_text("K=v\n")
    assert "secret pattern" in tools.write_file_draft(ctx, str(tmp_path / "n.py"), "x", [str(secret)])
    assert "secret pattern" in tools.write_file_draft(ctx, str(tmp_path / "out.env"), "x")
    assert chat.calls == []


def test_context_too_large(tmp_path):
    ref = tmp_path / "ref.py"
    ref.write_text("x = 1\n" * 1000)
    ctx, chat, _ = make({"num_ctx": 200})
    out = tools.write_file_draft(ctx, str(tmp_path / "n.py"), "x", [str(ref)])
    assert out.startswith("local-helper refused: context files are too large")
    assert chat.calls == []


def test_empty_generation_writes_nothing(tmp_path):
    target = tmp_path / "n.py"
    ctx, _, logged = make(replies=["   "])
    out = tools.write_file_draft(ctx, str(target), "x")
    assert out.startswith("local model unavailable (the local model returned an empty file). Write the file yourself.")
    assert not target.exists()
    assert logged[-1]["ok"] is False


def test_description_failure_still_writes(tmp_path):
    target = tmp_path / "n.py"
    ctx, _, _ = make(replies=[CODE], fail_on={1})
    out = tools.write_file_draft(ctx, str(target), "x")
    assert target.read_text() == CODE
    assert "(no description: the local model failed on the second call)" in out


def test_strip_fence():
    assert tools._strip_fence(FENCE + "js\nlet a;\n" + FENCE) == "let a;"
    assert tools._strip_fence("plain\n") == "plain\n"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_draft`
Expected: FAIL with `AttributeError: module 'tools' has no attribute 'write_file_draft'`

- [ ] **Step 3: Implement**

Add `import tempfile` to the imports at the top of `plugins/local-helper/server/tools.py`.

Append to `plugins/local-helper/server/tools.py`:
```python
DRAFT_SYSTEM = ("You write new source files for a coding agent. Output only the complete file contents: "
                "no explanations, no markdown fences.")
DESCRIBE = "Describe this file in at most 3 short lines: what it contains and anything a reviewer should check."
_FENCED = re.compile(r"^`{3}[\w+-]*\n(.*?)\n?`{3}\s*$", re.S)


def _strip_fence(text):
    m = _FENCED.match(text.strip())
    return m.group(1) if m else text


def _atomic_write(path, content):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".local-helper-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def write_file_draft(ctx, path, instructions, context_paths=None, model=None):
    stats = Stats(config.resolve_model(ctx.cfg, model))
    rec = {"kind": "tool", "tool": "write_file_draft", "path": config.norm_path(path)}

    def work():
        ctx_paths = list(context_paths or [])
        if len(ctx_paths) > 5:
            raise Refusal(f"{len(ctx_paths)} context files given (cap 5)")
        if config.is_secret(path, ctx.cfg):
            raise Refusal(f"{display(path)} matches a secret pattern")
        blocks = [f"=== {display(p)} ===\n{read_text(p, ctx.cfg)}" for p in ctx_paths]
        blocks.append(f"Write the new file {display(path)}.\nInstructions: {instructions}")
        prompt = "\n\n".join(blocks)
        if chunking.est_tokens(len(prompt) + len(DRAFT_SYSTEM)) > chunking.budget(ctx.cfg["num_ctx"]) // 2:
            raise Refusal("context files are too large for one local call; pass fewer or smaller context_paths")
        content = _strip_fence(_call(ctx, stats, prompt, strict=False, system=DRAFT_SYSTEM))
        if not content.strip():
            raise ollama.LocalModelError("the local model returned an empty file")
        if not content.endswith("\n"):
            content += "\n"
        target = path + ".draft" if os.path.exists(path) else path
        _atomic_write(target, content)
        try:
            description = _call(ctx, stats, f"{content}\n\n{DESCRIBE}", strict=False, system=GENERAL)
        except ollama.LocalModelError:
            description = "(no description: the local model failed on the second call)"
        n = len(content.splitlines())
        rec["lines"] = n
        head = f"Wrote {display(target)} ({n} lines)."
        if target != path:
            head += f" {display(path)} already exists, so it was left untouched; compare and rename the draft yourself."
        table = outline.format_table(outline.outline(content, path))
        result = _compose(head, stats, [], description, f"Outline:\n{table}",
                          "Check it with a ranged Read or by running it before relying on it.")
        return result, len(content)

    return _guard(ctx, rec, stats, "Write the file yourself.", work)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k "test_draft or test_ask or test_summarize"`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add plugins/local-helper/server/tools.py plugins/local-helper/tests/test_draft.py
git commit -m "Add write_file_draft, which writes new files atomically and never overwrites"
```

---

### Task 9: MCP server

**Files:**
- Create: `plugins/local-helper/server/server.py`
- Test: `plugins/local-helper/tests/test_server.py`

**Interfaces:**
- Consumes: `config.load`, `tools.make_ctx`, and the four `tools.*` functions.
- Produces: `server.mcp` (FastMCP named `local-helper`) with async tools `summarize_file`, `ask_files`, `ask_local`, `write_file_draft`; module global `server._ctx` (lazily built, replaceable in tests); CLI `server.py --check`. Claude sees the tools as `mcp__plugin_local-helper_local-helper__<name>`.

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_server.py`:
```python
import subprocess
import sys

import anyio

import server
from fakes import make


def test_server_lists_the_four_tools():
    async def names():
        return sorted(t.name for t in await server.mcp.list_tools())

    assert anyio.run(names) == ["ask_files", "ask_local", "summarize_file", "write_file_draft"]


def test_tool_routes_to_tools_module(monkeypatch):
    ctx, chat, _ = make(replies=["ok"])
    monkeypatch.setattr(server, "_ctx", ctx)
    out = anyio.run(server.ask_local, "hi")
    assert out.startswith("ok")
    assert "hi" in chat.calls[0]["prompt"]


def test_check_flag():
    r = subprocess.run([sys.executable, server.__file__, "--check"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert r.stdout.startswith("local-helper ok: model ")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_server`
Expected: FAIL with `ModuleNotFoundError: No module named 'server'`

- [ ] **Step 3: Implement server.py**

`plugins/local-helper/server/server.py`:
```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=1.2,<2", "httpx>=0.27,<1"]
# ///
"""local-helper MCP server (stdio): hands reading and drafting to a local Ollama model."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import anyio  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

import config  # noqa: E402
import tools  # noqa: E402

mcp = FastMCP("local-helper")
_ctx = None


def _get_ctx():
    global _ctx
    if _ctx is None:
        _ctx = tools.make_ctx(config.load())
    return _ctx


async def _run(fn, *args):
    ctx = _get_ctx()
    return await anyio.to_thread.run_sync(lambda: fn(ctx, *args))


@mcp.tool()
async def summarize_file(path: str, focus: str | None = None, model: str | None = None,
                         max_words: int = 250) -> str:
    """Summarize a large file with a local model without reading it into your context.

    Returns a summary (or an answer to `focus`), a table of line anchors taken from the file itself,
    and a footer with the local cost. Use an absolute path. The local model is small: confirm
    anything you will act on with a ranged Read (offset/limit) at the anchors.
    model: "default", "strong", or an Ollama tag.
    """
    return await _run(tools.summarize_file, path, focus, model, max_words)


@mcp.tool()
async def ask_files(question: str, paths: list[str] | None = None, glob: str | None = None,
                    text: str | None = None, model: str | None = None, max_words: int = 300) -> str:
    """Answer a question over several files, a glob, or pasted text (a log, test output) with a local model.

    Pass exactly one of paths (absolute), glob (e.g. C:/repo/src/**/*.py; at most 50 files / 2 MB),
    or text. For long command output, redirect it to a file and pass that path. Answers cite
    path:Lstart–end; verify with a ranged Read before acting.
    """
    return await _run(tools.ask_files, question, paths, glob, text, model, max_words)


@mcp.tool()
async def write_file_draft(path: str, instructions: str, context_paths: list[str] | None = None,
                           model: str | None = None) -> str:
    """Have a local model write a NEW file (tests, fixtures, stubs, boilerplate) straight to disk.

    Writes `path` if it does not exist, otherwise `path`.draft; never edits existing files. Up to
    5 context_paths are shown to the model. Returns the written path, line count, outline and a
    short description, not the code: review it with a ranged Read or by running it.
    """
    return await _run(tools.write_file_draft, path, instructions, context_paths, model)


@mcp.tool()
async def ask_local(prompt: str, context: str | None = None, model: str | None = None,
                    max_words: int = 300) -> str:
    """One call to the local model for small jobs: naming ideas, regex drafts, classifying short text."""
    return await _run(tools.ask_local, prompt, context, model, max_words)


def main():
    if "--check" in sys.argv:
        cfg = config.load()
        print(f"local-helper ok: model {cfg['model']}, ollama {cfg['ollama_url']}")
        return
    mcp.run()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_server`
Expected: all PASS

- [ ] **Step 5: Check the script runs under uv on its own**

Run: `uv run --script plugins/local-helper/server/server.py --check`
Expected: prints `local-helper ok: model qwen3:14b, ollama http://localhost:11434` (the first run also installs the inline dependencies into uv's cache).

- [ ] **Step 6: Commit**

```bash
git add plugins/local-helper/server/server.py plugins/local-helper/tests/test_server.py
git commit -m "Expose the four local-helper tools over an MCP stdio server"
```

---

### Task 10: Read gate hook

**Files:**
- Create: `plugins/local-helper/hooks/gate_read.py`
- Create: `plugins/local-helper/hooks/hooks.json`
- Test: `plugins/local-helper/tests/test_gate.py`

**Interfaces:**
- Consumes: `config.load/is_secret/norm_path`, `log.append/log_path`.
- Produces: `gate_read.decide(tool_input:dict, cfg:dict, env:dict, up=None) -> (decision:str, reason:str, lines:int|None)` with reasons `ranged | missing | not_text | secret | small | ollama_down | gate_off | over_threshold`; `gate_read.count_lines(path) -> int`; `gate_read.ollama_up(url, timeout=0.3) -> bool`; `gate_read.main(stdin, stdout, env) -> int` (always 0).

- [ ] **Step 1: Write the failing tests**

`plugins/local-helper/tests/test_gate.py`:
```python
import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import config
import gate_read

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "hooks", "gate_read.py")


def up(url):
    return True


def down(url):
    return False


def big(tmp_path, n=400, name="big.py"):
    p = tmp_path / name
    p.write_text("x = 1\n" * n)
    return str(p)


def decide(tool_input, env=None, probe=up):
    return gate_read.decide(tool_input, dict(config.DEFAULTS), env or {}, probe)


def test_ranged_reads_allowed(tmp_path):
    assert decide({"file_path": big(tmp_path), "offset": 1})[:2] == ("allow", "ranged")
    assert decide({"file_path": big(tmp_path), "limit": 2000})[:2] == ("allow", "ranged")


def test_allow_reasons(tmp_path):
    assert decide({"file_path": str(tmp_path / "nope.py")})[:2] == ("allow", "missing")
    assert decide({"file_path": big(tmp_path, name="report.pdf")})[:2] == ("allow", "not_text")
    assert decide({"file_path": big(tmp_path, name="prod.env")})[:2] == ("allow", "secret")
    assert decide({"file_path": big(tmp_path, n=349)}) == ("allow", "small", 349)
    assert decide({"file_path": big(tmp_path)}, probe=down) == ("allow", "ollama_down", 400)
    assert decide({"file_path": big(tmp_path)}, env={"LOCAL_HELPER_GATE": "off"}) == ("allow", "gate_off", 400)


def test_deny_at_threshold(tmp_path):
    assert decide({"file_path": big(tmp_path, n=350)}) == ("deny", "over_threshold", 350)
    assert decide({"file_path": big(tmp_path)}) == ("deny", "over_threshold", 400)


def test_count_lines(tmp_path):
    p = tmp_path / "f.txt"
    p.write_bytes(b"a\nb")
    assert gate_read.count_lines(str(p)) == 2
    p.write_bytes(b"")
    assert gate_read.count_lines(str(p)) == 0


def env_for(tmp_path):
    return {"LOCAL_HELPER_HOME": str(tmp_path / "home"), "LOCAL_HELPER_CONFIG": str(tmp_path / "none.json")}


def test_main_prints_deny_and_logs(tmp_path, monkeypatch):
    path = big(tmp_path)
    monkeypatch.setattr(gate_read, "ollama_up", lambda url, timeout=0.3: True)
    out = io.StringIO()
    stdin = io.StringIO(json.dumps({"tool_name": "Read", "tool_input": {"file_path": path}}))
    assert gate_read.main(stdin, out, env_for(tmp_path)) == 0
    hso = json.loads(out.getvalue())["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse" and hso["permissionDecision"] == "deny"
    assert hso["permissionDecisionReason"].startswith("big.py has 400 lines. Call the local-helper summarize_file tool")
    log_file = tmp_path / "home" / "usage.jsonl"
    rec = json.loads(log_file.read_text(encoding="utf-8").splitlines()[-1])
    assert (rec["kind"], rec["decision"], rec["reason"], rec["lines"]) == ("gate", "deny", "over_threshold", 400)
    assert rec["path"] == config.norm_path(path)


def test_main_allows_silently(tmp_path):
    out = io.StringIO()
    stdin = io.StringIO(json.dumps({"tool_input": {"file_path": big(tmp_path, n=3)}}))
    gate_read.main(stdin, out, env_for(tmp_path))
    assert out.getvalue() == ""
    rec = json.loads((tmp_path / "home" / "usage.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["reason"] == "small"


def test_main_survives_garbage(tmp_path):
    out = io.StringIO()
    assert gate_read.main(io.StringIO("not json"), out, env_for(tmp_path)) == 0
    assert out.getvalue() == ""


def test_hook_runs_as_a_script(tmp_path):
    class Tags(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Tags)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = dict(os.environ, **env_for(tmp_path),
                   LOCAL_HELPER_OLLAMA_URL="http://127.0.0.1:%d" % srv.server_port, NO_PROXY="127.0.0.1")
        r = subprocess.run([sys.executable, SCRIPT], input=json.dumps({"tool_input": {"file_path": big(tmp_path)}}),
                           capture_output=True, text=True, env=env, timeout=30)
    finally:
        srv.shutdown()
    assert r.returncode == 0
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `TEST -k test_gate`
Expected: FAIL with `ModuleNotFoundError: No module named 'gate_read'`

- [ ] **Step 3: Implement the hook and hooks.json**

`plugins/local-helper/hooks/gate_read.py`:
```python
"""PreToolUse hook on Read: steer un-ranged Reads of large text files to local-helper.

Standard library only and Python 3.7 compatible. Any error allows the Read.
"""
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "server"))

import config  # noqa: E402
import log as usage_log  # noqa: E402

NOT_TEXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".ipynb"}
DENY = ("{name} has {lines:,} lines. Call the local-helper summarize_file tool (optionally with a focus) "
        "for an overview and line anchors, then Read with offset/limit for the exact lines you need. "
        "If you truly need the whole file, Read it with an explicit limit.")


def count_lines(path):
    n = 0
    last = b"\n"
    with open(path, "rb") as f:
        while True:
            block = f.read(1 << 20)
            if not block:
                break
            n += block.count(b"\n")
            last = block[-1:]
    return n + (0 if last == b"\n" else 1)


def ollama_up(url, timeout=0.3):
    try:
        with urllib.request.urlopen(url + "/api/tags", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def decide(tool_input, cfg, env, up=None):
    """Return (decision, reason, lines). The first matching rule decides."""
    up = up or ollama_up
    path = tool_input.get("file_path") or ""
    if tool_input.get("offset") is not None or tool_input.get("limit") is not None:
        return "allow", "ranged", None
    if not os.path.isfile(path):
        return "allow", "missing", None
    if os.path.splitext(path)[1].lower() in NOT_TEXT:
        return "allow", "not_text", None
    if config.is_secret(path, cfg):
        return "allow", "secret", None
    lines = count_lines(path)
    if lines < cfg["gate_min_lines"]:
        return "allow", "small", lines
    if not up(cfg["ollama_url"]):
        return "allow", "ollama_down", lines
    if (env.get("LOCAL_HELPER_GATE") or "").lower() == "off":
        return "allow", "gate_off", lines
    return "deny", "over_threshold", lines


def main(stdin=None, stdout=None, env=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    env = os.environ if env is None else env
    try:
        data = json.load(stdin)
        tool_input = data.get("tool_input") or {}
        path = tool_input.get("file_path") or ""
        decision, reason, lines = decide(tool_input, config.load(env), env)
        usage_log.append({"kind": "gate", "path": config.norm_path(path) if path else "", "lines": lines,
                          "decision": decision, "reason": reason}, usage_log.log_path(env))
        if decision == "deny":
            json.dump({"hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": DENY.format(name=os.path.basename(path), lines=lines),
            }}, stdout)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

`plugins/local-helper/hooks/hooks.json`:
```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Read",
        "hooks": [
          {
            "type": "command",
            "command": "python \"${CLAUDE_PLUGIN_ROOT}/hooks/gate_read.py\"",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `TEST -k test_gate`
Expected: all PASS

- [ ] **Step 5: Check Python 3.7 compatibility with the system interpreter**

Run: `python --version` and expect `Python 3.7.x`. Then run:
`python -m py_compile plugins/local-helper/hooks/gate_read.py plugins/local-helper/server/config.py plugins/local-helper/server/log.py`
Expected: no output, exit 0.

Then run: `echo '{"tool_input":{"file_path":"README.md"}}' | python plugins/local-helper/hooks/gate_read.py; echo "exit $?"`
Expected: `exit 0` with no other output (README.md is under 350 lines).

- [ ] **Step 6: Commit**

```bash
git add plugins/local-helper/hooks plugins/local-helper/tests/test_gate.py
git commit -m "Add the Read gate that steers large un-ranged Reads to local-helper"
```

---

### Task 11: Skill, docs, marketplace and integration test

**Files:**
- Create: `plugins/local-helper/skills/local-helper/SKILL.md`
- Create: `plugins/local-helper/tests/test_integration.py`
- Modify: `.claude-plugin/marketplace.json` (add the entry)
- Modify: `README.md` (plugin table row and a setup section)

**Interfaces:**
- Consumes: `tools.make_ctx`, `tools.summarize_file`, `gate_read.ollama_up`, `config.load`.

- [ ] **Step 1: Write the integration test**

`plugins/local-helper/tests/test_integration.py`:
```python
import pytest

import config
import gate_read
import tools

CFG = config.load()

pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(not gate_read.ollama_up(CFG["ollama_url"], timeout=1), reason="Ollama is not running"),
]

PY = '''import os

class Parser:
    def __init__(self):
        self.x = 1

    def parse(self, s):
        return s

def main():
    Parser().parse("x")
'''


def test_summarize_file_with_the_real_model(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    out = tools.summarize_file(tools.make_ctx(CFG), str(f))
    assert "L3–9  class Parser" in out
    assert "[local %s · " % CFG["model"] in out
    assert not out.startswith("local model unavailable")
```

- [ ] **Step 2: Run it against your local Ollama**

Run: `TEST -k test_integration -v`
Expected: PASS within about 60 s if Ollama is running with `qwen3:14b` pulled. SKIPPED if Ollama is not running. If it fails with `HTTP 404`, run `ollama pull qwen3:14b`.

- [ ] **Step 3: Write the skill**

`plugins/local-helper/skills/local-helper/SKILL.md`:
```markdown
---
name: local-helper
description: Use when you need the gist of a large file (over ~350 lines), need to find where something is handled across many files, need to triage a long log or test output, or need a first draft of a new boilerplate file (tests, fixtures, stubs). Hands the reading or writing to a local Ollama model so the text stays out of your context.
---

# local-helper

Four MCP tools run a small local model (qwen3:14b by default) on this machine. They are cheap ways to read, never a source of truth.

| Tool | Use it for |
| --- | --- |
| `summarize_file(path, focus?)` | Getting oriented in a large or unfamiliar file. Returns a summary plus line anchors taken from the file itself. |
| `ask_files(question, paths \| glob \| text)` | "Where is X handled?" across many files; triaging a long log or test run. For command output, redirect it to a file and pass the path. |
| `write_file_draft(path, instructions, context_paths?)` | First drafts of NEW tests, fixtures, stubs, boilerplate. Writes to disk; you get the path and outline, not the code. |
| `ask_local(prompt, context?)` | Small one-off jobs: naming ideas, regex drafts, classifying short text. |

## Do not delegate

- Code you are about to edit: Read that range yourself.
- Subtle reasoning: concurrency, security, numerical correctness, anything where a wrong answer is costly.
- Small files: reading them directly is cheaper than a local call.

## Always

- Treat answers as leads. Before acting, confirm with a ranged Read (offset/limit) at the anchors or citations.
- Inspect or run a drafted file before calling the work done. A `.draft` file means the target already existed: compare, then rename it yourself.
- If an answer is vague or contradicts itself, retry once with `model: "strong"`.

## The Read gate

Reads of text files with 350+ lines and no offset/limit are denied while Ollama is running. Use `summarize_file`, or Read with offset/limit. If you truly need the whole file, Read it with an explicit limit. If a local tool says the model is unavailable, read the file yourself in ranges.
```

- [ ] **Step 4: Add the marketplace entry**

In `.claude-plugin/marketplace.json`, append to the `plugins` array (after the `usage-guard` entry, adding a comma after its closing brace):
```json
    {
      "name": "local-helper",
      "source": "./plugins/local-helper",
      "description": "Hands bulk file reading, log triage and boilerplate writing to a local Ollama model, so large files stay out of Claude's context"
    }
```

- [ ] **Step 5: Update the README**

In `README.md`, add this row to the plugin table after the `usage-guard` row:
```markdown
| `local-helper` | Hands bulk reading to a local Ollama model. Four MCP tools (`summarize_file`, `ask_files`, `write_file_draft`, `ask_local`) return short answers with line anchors taken from the file, and a hook denies un-ranged Reads of files with 350+ lines while Ollama is up. Usage report: `python plugins/local-helper/server/log.py report --since 7d`. Tests: `uv run --python 3.12 --with pytest --with "httpx>=0.27,<1" --with "mcp>=1.2,<2" pytest plugins/local-helper -q`. |
```

Then add this section at the end of `README.md`:
```markdown
## local-helper setup

Needs [Ollama](https://ollama.com) running locally and [uv](https://docs.astral.sh/uv/) on PATH.

1. `ollama pull qwen3:14b` (default) and optionally `ollama pull gpt-oss:20b` (the `strong` model).
2. Warm uv's cache once, so the MCP server starts quickly: `uv run --script <plugin dir>/server/server.py --check`.
3. Optional settings in `~/.claude/local-helper.json`, e.g. `{"model": "phi4", "num_ctx": 16384, "gate_min_lines": 500}`. Every key can also be set as `LOCAL_HELPER_<KEY>`. The context size is sent with each request, so no Modelfile is needed.
4. Turn the Read gate off for a session with `LOCAL_HELPER_GATE=off`.

Every tool call and gate decision is logged to `~/.claude/local-helper/usage.jsonl`. `python <plugin dir>/server/log.py report --since 7d` prints the measured savings.
```

- [ ] **Step 6: Run the whole suite**

Run: `TEST`
Expected: all PASS. The integration test passes or is skipped depending on whether Ollama is running.

- [ ] **Step 7: Commit**

```bash
git add plugins/local-helper/skills plugins/local-helper/tests/test_integration.py .claude-plugin/marketplace.json README.md
git commit -m "Add the local-helper skill, docs, marketplace entry and Ollama integration test"
```

- [ ] **Step 8: Try it in Claude Code (manual)**

1. Install from the local checkout: `claude plugin marketplace add C:/Users/Alex/claude-kit`, then `claude plugin install local-helper@claude-kit` (user scope). Start a new session.
2. In that session, ask Claude to read a file with more than 350 lines. Expect a denial naming `summarize_file`, followed by a `mcp__plugin_local-helper_local-helper__summarize_file` call that returns anchors and a footer.
3. Run `python C:/Users/Alex/claude-kit/plugins/local-helper/server/log.py report` and expect one deny and one `summarize_file` call, counted as `after a deny: 1 summarize_file`.
