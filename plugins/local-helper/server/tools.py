"""The local-helper tools. Each returns text for Claude and never raises."""
import glob as globmod
import os
import re
import tempfile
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
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data[:8192]:
        raise Refusal(f"{display(path)} looks binary")
    return data.decode("utf-8-sig", errors="replace")


def file_source(path, text):
    anchors = outline.outline(text, path)
    return Source(display(path), outline.split_lines(text), frozenset(outline.top_level_starts(anchors)))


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
    # Non-strict: an overflow here only warns, so it cannot re-run the whole map phase.
    return _call(ctx, stats, prompt, strict=False), gaps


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
        cap = ctx.cfg["file_max_bytes"]
        if os.path.isfile(path) and not config.is_secret(path, ctx.cfg) and os.path.getsize(path) > cap:
            raise Refusal(f"{display(path)} is {os.path.getsize(path)} bytes (cap {cap}); "
                          "use ask_files on a smaller selection, grep, or Read with offset/limit")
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


CITE = re.compile(r"(?P<path>(?:[A-Za-z]:)?[\w./\\-]+):L(?P<s>\d+)(?:[–-](?P<e>\d+))?")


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
            sources = [Source("text", outline.split_lines(text))]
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


DRAFT_SYSTEM = ("You write new source files for a coding agent. Output only the complete file contents: "
                "no explanations, no markdown fences.")
DESCRIBE = "Describe this file in at most 3 short lines: what it contains and anything a reviewer should check."
_FENCED = re.compile(r"^`{3}[\w+-]*\n(.*?)\n?`{3}\s*$", re.S)


def _strip_fence(text):
    m = _FENCED.match(text.strip())
    return m.group(1) if m else text


def _publish(path, content):
    """Write content to the first free candidate (path, path.draft, path.draft.1, ...) and return its name.
    Never replaces an existing file: os.link fails if the candidate exists."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".local-helper-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        candidates = [path, path + ".draft"] + [f"{path}.draft.{i}" for i in range(1, 100)]
        for candidate in candidates:
            try:
                os.link(tmp, candidate)
                return candidate
            except FileExistsError:
                continue
            except OSError:  # hard links unsupported here: fall back to a check-then-rename
                if not os.path.exists(candidate):
                    os.replace(tmp, candidate)
                    return candidate
        raise Refusal("too many drafts")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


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
        target = _publish(path, content)
        try:
            description = _call(ctx, stats, f"{content}\n\n{DESCRIBE}", strict=False, system=GENERAL)
        except ollama.LocalModelError:
            description = "(no description: the local model failed on the second call)"
        n = len(outline.split_lines(content))
        rec["lines"] = n
        head = f"Wrote {display(target)} ({n} lines)."
        if target != path:
            head += f" {display(path)} already exists, so it was left untouched; compare and rename the draft yourself."
        table = outline.format_table(outline.outline(content, path))
        result = _compose(head, stats, [], description, f"Outline:\n{table}",
                          "Check it with a ranged Read or by running it before relying on it.")
        return result, len(content)

    return _guard(ctx, rec, stats, "Write the file yourself.", work)
