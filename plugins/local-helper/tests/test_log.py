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


def test_append_never_raises_on_bad_values(tmp_path):
    p = tmp_path / "usage.jsonl"
    log.append({"kind": "gate", "x": {1}}, str(p))
    log.append({"kind": "gate", "p": "\udc80"}, str(p))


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
    assert "latency: median 15.0s, p90 20.0s" in out
    assert "5 reads checked, 3 denied (60%)" in out
    assert "after a deny: 1 summarize_file, 1 ranged Read, 1 neither" in out
    assert "Total: ~10,000 Claude tokens avoided" in out


def test_report_empty():
    out = log.report([])
    assert "none" in out
    assert "0 reads checked" in out


def test_follow_up_counts_from_tool_start(tmp_path):
    p = tmp_path / "u.jsonl"
    write(p, [
        {"ts": iso(0), "kind": "gate", "path": "a.py", "decision": "deny", "reason": "over_threshold"},
        {"ts": iso(200), "kind": "tool", "tool": "summarize_file", "path": "a.py", "secs": 150.0, "ok": True},
    ])
    out = log.report(log.read(str(p)))
    assert "after a deny: 1 summarize_file, 0 ranged Read, 0 neither" in out


def test_read_survives_invalid_utf8(tmp_path):
    p = tmp_path / "u.jsonl"
    good = json.dumps({"ts": iso(-60), "kind": "tool"}).encode("utf-8")
    p.write_bytes(b"\xff\xfe bad\n" + good + b"\n")
    assert [r["kind"] for r in log.read(str(p))] == ["tool"]
