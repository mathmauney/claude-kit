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


def test_check_citations_windows_backslash_paths():
    sources = [tools.Source("src/app.py", ["x"] * 10)]
    answer, dropped = tools.check_citations(
        "see src\\app.py:L2 and other\\app.py:L2", sources)
    assert answer == "see src\\app.py:L2 and [citation removed]"
    assert dropped == 1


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


def test_check_citations_keeps_drive_letter_paths():
    sources = [tools.Source("D:/elsewhere/x.py", ["x"] * 20)]
    answer, dropped = tools.check_citations(
        "see D:/elsewhere/x.py:L10–12 and D:/elsewhere/x.py:L30-31", sources)
    assert answer == "see D:/elsewhere/x.py:L10–12 and [citation removed]"
    assert dropped == 1
