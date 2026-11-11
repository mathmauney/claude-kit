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
                   LOCAL_HELPER_OLLAMA_URL="http://127.0.0.1:%d" % srv.server_port,
                   HTTP_PROXY="http://127.0.0.1:9", http_proxy="http://127.0.0.1:9")
        env.pop("NO_PROXY", None)
        env.pop("no_proxy", None)
        env.pop("LOCAL_HELPER_GATE", None)
        r = subprocess.run([sys.executable, SCRIPT], input=json.dumps({"tool_input": {"file_path": big(tmp_path)}}),
                           capture_output=True, text=True, env=env, timeout=30)
    finally:
        srv.shutdown()
    assert r.returncode == 0
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_hook_decodes_non_ascii_path_as_utf8(tmp_path):
    class Tags(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    path = big(tmp_path, name="big_é.py")
    srv = HTTPServer(("127.0.0.1", 0), Tags)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = dict(os.environ, **env_for(tmp_path),
                   LOCAL_HELPER_OLLAMA_URL="http://127.0.0.1:%d" % srv.server_port,
                   HTTP_PROXY="http://127.0.0.1:9", http_proxy="http://127.0.0.1:9")
        env.pop("NO_PROXY", None)
        env.pop("no_proxy", None)
        env.pop("LOCAL_HELPER_GATE", None)
        payload = json.dumps({"tool_input": {"file_path": path}}).encode("utf-8")
        r = subprocess.run([sys.executable, SCRIPT], input=payload, capture_output=True, timeout=30)
    finally:
        srv.shutdown()
    assert r.returncode == 0
    hso = json.loads(r.stdout.decode("utf-8"))["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert hso["permissionDecisionReason"].startswith("big_é.py has 400 lines.")


def test_binary_content_allowed(tmp_path):
    p = tmp_path / "blob.dat"
    p.write_bytes(b"abc\0def\n" * 500)
    assert decide({"file_path": str(p)}) == ("allow", "binary", None)
