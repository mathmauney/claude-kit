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
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + "/api/tags", timeout=timeout) as resp:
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
    with open(path, "rb") as f:
        if b"\0" in f.read(8192):
            return "allow", "binary", None
    lines = count_lines(path)
    if lines < cfg["gate_min_lines"]:
        return "allow", "small", lines
    if not up(cfg["ollama_url"]):
        return "allow", "ollama_down", lines
    if (env.get("LOCAL_HELPER_GATE") or "").lower() == "off":
        return "allow", "gate_off", lines
    return "deny", "over_threshold", lines


def main(stdin=None, stdout=None, env=None):
    stdout = stdout or sys.stdout
    env = os.environ if env is None else env
    try:
        if stdin is None:
            # Real hook run: decode as UTF-8 ourselves. sys.stdin uses the locale code page
            # (cp1252 on Windows), which mangles non-ASCII paths such as "José".
            data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        else:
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
