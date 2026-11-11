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
