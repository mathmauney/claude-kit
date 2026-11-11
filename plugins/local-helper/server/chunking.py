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
    """Pick where the next chunk starts, given that line i no longer fits in the chunk starting at `start`.

    Only cut points in the back half of the span (from `floor` to `i`) are considered, so every chunk
    is at least about half the budget. A top-level definition boundary anywhere in that half beats a
    blank line. With neither, the cut is a hard cut at line `i`.
    """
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
