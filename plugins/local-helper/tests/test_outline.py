import outline

PY = '''import os

class Parser:
    def __init__(self):
        self.x = 1

    def parse(self, s):
        return s

def main():
    Parser().parse("x")
'''

FENCE = "`" * 3


def rows(anchors):
    return [(a.start, a.end, a.kind, a.name) for a in anchors]


def test_python_anchors_and_nesting():
    assert rows(outline.outline(PY, "m.py")) == [
        (3, 9, "class", "Parser"),
        (4, 6, "def", "__init__"),
        (7, 9, "def", "parse"),
        (10, 11, "def", "main"),
    ]


def test_js_ts():
    src = ("export async function load(url) {\n  return fetch(url);\n}\n"
           "export const add = (a, b) => a + b;\nclass Store {\n}\n")
    assert rows(outline.outline(src, "x.ts")) == [
        (1, 3, "function", "load"), (4, 4, "const", "add"), (5, 6, "class", "Store")]


def test_go():
    src = "package main\n\ntype Server struct {\n}\n\nfunc (s *Server) Start() error {\n\treturn nil\n}\n"
    assert rows(outline.outline(src, "s.go")) == [(3, 5, "type", "Server"), (6, 8, "func", "Start")]


def test_rust():
    src = "pub struct Cache {\n}\nimpl Cache {\n    pub fn get(&self) -> u8 { 0 }\n}\n"
    assert rows(outline.outline(src, "c.rs")) == [
        (1, 2, "struct", "Cache"), (3, 5, "impl", "Cache"), (4, 5, "fn", "get")]


def test_java():
    src = ("public class App {\n    private int count = 0;\n"
           "    public static void main(String[] args) {\n        System.out.println(\"hi\");\n    }\n}\n")
    assert rows(outline.outline(src, "App.java")) == [(1, 6, "class", "App"), (3, 6, "method", "main")]


def test_markdown_headings_skip_code_fences():
    src = "\n".join(["# Title", "intro", "## Install", FENCE + "bash", "# not a heading", FENCE, "## Usage"]) + "\n"
    assert rows(outline.outline(src, "README.md")) == [
        (1, 7, "heading", "Title"), (3, 6, "heading", "Install"), (7, 7, "heading", "Usage")]


def test_fallback_windows_for_unknown_types_and_no_definitions():
    assert rows(outline.outline("x\n" * 250, "data.txt")) == [
        (1, 100, "lines", ""), (101, 200, "lines", ""), (201, 250, "lines", "")]
    assert rows(outline.outline("x = 1\n" * 5, "consts.py")) == [(1, 5, "lines", "")]


def test_top_level_starts():
    assert outline.top_level_starts(outline.outline(PY, "m.py")) == {3, 10}
    assert outline.top_level_starts(outline.outline("x\n" * 5, "a.txt")) == set()


def test_format_table_rows():
    table = outline.format_table(outline.outline(PY, "m.py"))
    assert table.splitlines() == [
        "L3–9  class Parser", "L4–6  def __init__", "L7–9  def parse", "L10–11  def main"]
    assert outline.format_table(outline.outline("x\n" * 5, "a.txt")) == "L1–5  lines"


def test_format_table_trims_with_focus_first_in_file_order():
    anchors = [outline.Anchor(i * 10 + 1, i * 10 + 1 + (i % 7), "def", "fn%d" % i, 0) for i in range(60)]
    anchors.append(outline.Anchor(700, 701, "def", "load_config", 0))
    table = outline.format_table(anchors, focus="where is config loaded", limit=10)
    lines = table.splitlines()
    assert len(lines) == 11
    assert "L700–701  def load_config" in lines
    assert lines[-1] == "(51 more anchors not shown)"
    starts = [int(r.split("–")[0][1:]) for r in lines[:-1]]
    assert starts == sorted(starts)
