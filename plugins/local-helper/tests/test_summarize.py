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


def test_form_feed_line_keeps_newline_numbering(tmp_path):
    f = tmp_path / "ff.txt"
    f.write_bytes(b"one\ntwo\n\x0c\nfour\n")
    ctx, chat, _ = make()
    tools.summarize_file(ctx, str(f))
    prompt = chat.calls[0]["prompt"]
    assert "    3| \x0c" in prompt
    assert "    4| four" in prompt


def test_over_cap_file_refused_before_reading(tmp_path):
    f = tmp_path / "huge.py"
    f.write_bytes(b"x = 1\n" * 100)
    ctx, chat, logged = make({"file_max_bytes": 100})
    out = tools.summarize_file(ctx, str(f))
    assert out.startswith("local-helper refused: ")
    assert "huge.py is 600 bytes (cap 100); use ask_files on a smaller selection, grep, or Read with offset/limit" in out
    assert chat.calls == []
    assert logged[-1]["ok"] is False


def test_combine_overflow_warns_without_rerunning_map(tmp_path):
    f = big_file(tmp_path)
    probe, probe_chat, _ = make({"num_ctx": 2048})
    tools.summarize_file(probe, str(f))
    n = len(probe_chat.calls)
    assert n > 2
    ctx, chat, _ = make({"num_ctx": 2048}, prompt_tokens=[100] * (n - 1) + [2000])
    out = tools.summarize_file(ctx, str(f))
    assert len(chat.calls) == n
    assert "⚠ the local model may have cut off part of the input" in out
    assert "retried with smaller chunks" not in out


def test_utf16_bom_file_is_summarized(tmp_path):
    f = tmp_path / "ps.txt"
    f.write_bytes("alpha\nbeta\n".encode("utf-16"))
    ctx, chat, _ = make(replies=["ok"])
    out = tools.summarize_file(ctx, str(f))
    assert out.startswith("ok")
    assert "    2| beta" in chat.calls[0]["prompt"]


def test_utf8_bom_is_dropped_so_markdown_anchors_work(tmp_path):
    f = tmp_path / "doc.md"
    f.write_bytes("\ufeff# Title\n## Sub\n".encode("utf-8"))
    ctx, _, _ = make()
    out = tools.summarize_file(ctx, str(f))
    assert "L1" in out and "Title" in out
    assert tools.read_text(str(f), ctx.cfg).startswith("# Title")
