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
        (r"^(?P<indent>[ \t]*)" + _MOD + r"+(?P<name>[A-Z]\w*)[ \t]*\([^;]*$", "constructor"),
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

def _compile(pat):
    # A pattern is either a regex, or (regex, fixed kind) for kinds the regex cannot name itself.
    if isinstance(pat, tuple):
        return re.compile(pat[0]), pat[1]
    return re.compile(pat), None


_COMPILED = {lang: [_compile(p) for p in pats] for lang, pats in PATTERNS.items()}


def split_lines(text):
    """Split on "\\n" only, so line numbers match readers that count newlines."""
    if not text:
        return []
    parts = text.split("\n")
    if text.endswith("\n"):
        parts.pop()
    return [p[:-1] if p.endswith("\r") else p for p in parts]


def _words(name):
    """Lowercase words of an anchor name, split on non-alphanumerics and camelCase boundaries."""
    out = []
    for part in re.split(r"[^A-Za-z0-9]+", name):
        out += [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", part)]
    return out


def windows(n):
    return [Anchor(s, min(s + WINDOW - 1, n), "lines", "", 0) for s in range(1, n + 1, WINDOW)]


def outline(text, path):
    lines = split_lines(text)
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
            for rx, fixed in _COMPILED[lang]:
                m = rx.match(line)
                if m:
                    indent = m.group("indent")
                    depth = len(indent) if lang == "md" else len(indent.expandtabs(4))
                    kind = "heading" if lang == "md" else (fixed or m.groupdict().get("kind") or "method")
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
        words = {w for w in re.findall(r"[a-z0-9]+", (focus or "").lower()) if len(w) >= 3}
        hits = sorted((a for a in anchors if words.intersection(_words(a.name))),
                      key=lambda a: a.end - a.start, reverse=True)
        hit_set = set(hits)
        rest = sorted((a for a in anchors if a not in hit_set), key=lambda a: a.end - a.start, reverse=True)
        chosen = sorted((hits + rest)[:limit], key=lambda a: a.start)
    rows = [f"L{a.start}–{a.end}  {a.kind} {a.name}".rstrip() for a in chosen]
    if len(anchors) > limit:
        rows.append(f"({len(anchors) - limit} more anchors not shown)")
    return "\n".join(rows)
