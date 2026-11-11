import os

import tools
from fakes import FakeChat, make

FENCE = "`" * 3
CODE = "def test_x():\n    assert True\n"


class _RacingChat(FakeChat):
    """Creates the target file during the first model call, as a concurrent writer would."""

    def __init__(self, target, **kw):
        super().__init__(**kw)
        self.target = target

    def __call__(self, model, system, prompt, num_ctx):
        if not self.calls:
            with open(self.target, "w", encoding="utf-8") as f:
                f.write("raced\n")
        return super().__call__(model, system, prompt, num_ctx)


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


def test_existing_draft_is_not_overwritten(tmp_path):
    target = tmp_path / "keep.py"
    target.write_text("original\n")
    draft = tmp_path / "keep.py.draft"
    draft.write_text("edited draft\n")
    ctx, _, _ = make(replies=[CODE, "desc"])
    out = tools.write_file_draft(ctx, str(target), "rewrite")
    assert target.read_text() == "original\n"
    assert draft.read_text() == "edited draft\n"
    assert (tmp_path / "keep.py.draft.1").read_text() == CODE
    assert "keep.py.draft.1" in out
    assert "already exists, so it was left untouched" in out
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".local-helper-")]


def test_file_created_during_generation_is_preserved(tmp_path):
    target = tmp_path / "n.py"
    ctx, _, _ = make()
    ctx.chat = _RacingChat(str(target), replies=[CODE, "desc"])
    tools.write_file_draft(ctx, str(target), "x")
    assert target.read_text() == "raced\n"
    assert (tmp_path / "n.py.draft").read_text() == CODE
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".local-helper-")]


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
