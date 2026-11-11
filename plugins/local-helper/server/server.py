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
    and a footer with the local cost. Use an absolute path: a relative path resolves against the
    server's working directory, not the session's. The local model is small: confirm anything you
    will act on with a ranged Read (offset/limit) at the anchors.
    model: "default", "strong", or an Ollama tag. max_words caps the answer length.
    """
    return await _run(tools.summarize_file, path, focus, model, max_words)


@mcp.tool()
async def ask_files(question: str, paths: list[str] | None = None, glob: str | None = None,
                    text: str | None = None, model: str | None = None, max_words: int = 300) -> str:
    """Answer a question over several files, a glob, or pasted text (a log, test output) with a local model.

    Pass exactly one of paths (absolute), glob (e.g. C:/repo/src/**/*.py; at most 50 files / 2 MB),
    or text. For long command output, redirect it to a file and pass that path. Answers cite
    path:Lstart–end; verify with a ranged Read before acting. Relative paths and globs resolve against
    the server's working directory, not the session's, so use absolute paths.
    model: "default", "strong", or an Ollama tag. max_words caps the answer length.
    """
    return await _run(tools.ask_files, question, paths, glob, text, model, max_words)


@mcp.tool()
async def write_file_draft(path: str, instructions: str, context_paths: list[str] | None = None,
                           model: str | None = None) -> str:
    """Have a local model write a NEW file (tests, fixtures, stubs, boilerplate) straight to disk.

    Writes `path` if it does not exist, otherwise the first free `path`.draft, `path`.draft.1, ...;
    never edits existing files. Use absolute paths (path and context_paths): relative paths resolve
    against the server's working directory, not the session's. Up to 5 context_paths are shown to
    the model. Returns the written path, line count, outline and a short description, not the code:
    review it with a ranged Read or by running it.
    model: "default", "strong", or an Ollama tag.
    """
    return await _run(tools.write_file_draft, path, instructions, context_paths, model)


@mcp.tool()
async def ask_local(prompt: str, context: str | None = None, model: str | None = None,
                    max_words: int = 300) -> str:
    """One call to the local model for small jobs: naming ideas, regex drafts, classifying short text.

    The answer comes from a small model: check it before relying on it.
    model: "default", "strong", or an Ollama tag. max_words caps the answer length.
    """
    return await _run(tools.ask_local, prompt, context, model, max_words)


def main():
    if "--check" in sys.argv:
        cfg = config.load()
        print(f"local-helper ok: model {cfg['model']}, ollama {cfg['ollama_url']}")
        return
    mcp.run()


if __name__ == "__main__":
    main()
