"""Deterministic line anchors: definitions and headings mapped to line ranges. No model involved."""
import os
import re
from dataclasses import dataclass

WINDOW = 100


@dataclass(frozen=True)
class Anchor:
    start: int
    end: int
    kind: str
    name: str
    depth: int


_MOD = (r"(?:(?:public|private|protected|internal|static|final|abstract|override|virtual|async|"
        r"synchronized|sealed|partial)[ \t]+)")

PATTERNS = {
    "py": [r"^(?P<indent>[ \t]*)(?:async[ \t]+)?(?P<kind>def|class)[ \t]+(?P<name>\w+)"],
    "js": [
        r"^(?P<indent>[ \t]*)(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?"
        r"(?P<kind>function\*?|class)[ \t]+(?P<name>[\w$]+)",
        r"^(?P<indent>[ \t]*)(?:export[ \t]+)?(?P<kind>const)[ \t]+(?P<name>[\w$]+)[ \t]*=[ \t]*"
        r"(?:async[ \t]*)?(?:\([^)]*\)|[\w$]+)[ \t]*=>",
    ],
    "java": [
        r"^(?P<indent>[ \t]*)" + _MOD + r"*(?P<kind>class|interface|enum|record|struct)[ \t]+(?P<name>\w+)",
        r"^(?P<indent>[ \t]*)" + _MOD + r"+(?:[\w<>\[\],.?]+[ \t]+)+(?P<name>\w+)[ \t]*\((?P<kind>)[^;]*$",
    ],
    "go": [
        r"^(?P<indent>)(?P<kind>func)[ \t]+(?:\([^)]*\)[ \t]*)?(?P<name>\w+)",
        r"^(?P<indent>)(?P<kind>type)[ \t]+(?P<name>\w+)",
    ],
    "rs": [
        r"^(?P<indent>[ \t]*)(?:pub(?:\([^)]*\))?[ \t]+)?(?:async[ \t]+)?(?:unsafe[ \t]+)?"
        r"(?P<kind>fn|struct|enum|trait|impl|mod)\b[ \t]*(?:<[^>]*>[ \t]*)?(?P<name>[\w:]+)",
    ],
    "md": [r"^(?P<indent>#{1,6})[ \t]+(?P<name>.+?)[ \t]*#*[ \t]*$"],
}

EXT = {
    ".py": "py", ".pyi": "py",
    ".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".mjs": "js", ".cjs": "js",
    ".java": "java", ".cs": "java",
    ".go": "go", ".rs": "rs",
    ".md": "md", ".markdown": "md",
}

_COMPILED = {lang: [re.compile(p) for p in pats] for lang, pats in PATTERNS.items()}


def windows(n):
    return [Anchor(s, min(s + WINDOW - 1, n), "lines", "", 0) for s in range(1, n + 1, WINDOW)]


def outline(text, path):
    lines = text.splitlines()
    n = len(lines)
    lang = EXT.get(os.path.splitext(path)[1].lower())
    found = []
    if lang:
        in_fence = False
        for i, line in enumerate(lines, 1):
            if lang == "md" and line.lstrip().startswith(("`" * 3, "~~~")):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for rx in _COMPILED[lang]:
                m = rx.match(line)
                if m:
                    indent = m.group("indent")
                    depth = len(indent) if lang == "md" else len(indent.expandtabs(4))
                    kind = "heading" if lang == "md" else (m.groupdict().get("kind") or "method")
                    found.append((i, depth, kind, m.group("name").strip()))
                    break
    if not found:
        return windows(n)
    anchors = []
    for k, (start, depth, kind, name) in enumerate(found):
        end = n
        for start2, depth2, _, _ in found[k + 1:]:
            if depth2 <= depth:
                end = start2 - 1
                break
        anchors.append(Anchor(start, end, kind, name, depth))
    return anchors


def top_level_starts(anchors):
    real = [a for a in anchors if a.kind != "lines"]
    if not real:
        return set()
    top = min(a.depth for a in real)
    return {a.start for a in real if a.depth == top}


def format_table(anchors, focus=None, limit=40):
    chosen = list(anchors)
    if len(chosen) > limit:
        words = [w for w in re.findall(r"[a-z0-9]+", (focus or "").lower()) if len(w) >= 3]
        hits = [a for a in anchors if any(w in a.name.lower() for w in words)]
        hit_set = set(hits)
        rest = sorted((a for a in anchors if a not in hit_set), key=lambda a: a.end - a.start, reverse=True)
        chosen = sorted((hits + rest)[:limit], key=lambda a: a.start)
    rows = [f"L{a.start}–{a.end}  {a.kind} {a.name}".rstrip() for a in chosen]
    if len(anchors) > limit:
        rows.append(f"({len(anchors) - limit} more anchors not shown)")
    return "\n".join(rows)
