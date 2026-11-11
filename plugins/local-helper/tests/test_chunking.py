import chunking


def lines_of(n, width=10):
    return ["%0*d" % (width, i) for i in range(1, n + 1)]  # each line is `width` chars


def spans(chunks):
    return [(c.start, c.end) for c in chunks]


def test_estimates():
    assert chunking.est_tokens(7) == 2
    assert chunking.est_tokens(8) == 3
    assert chunking.budget(32768) == 22937


def test_single_chunk_when_it_fits():
    assert spans(chunking.chunk_lines(lines_of(10), budget_tokens=1000)) == [(1, 10)]


def test_empty_input_has_no_chunks():
    assert chunking.chunk_lines([], budget_tokens=1000) == []


def test_chunks_respect_budget_and_cover_every_line():
    lines = lines_of(1000)
    chunks = chunking.chunk_lines(lines, budget_tokens=500)  # 1750 chars; 18 per numbered line
    assert chunks[0].start == 1 and chunks[-1].end == 1000
    for a, b in zip(chunks, chunks[1:]):
        assert b.start == a.end + 1
    assert all(c.chars <= 1750 for c in chunks)
    assert [line for c in chunks for line in c.lines] == lines


def test_hard_cut_when_no_boundary_or_blank():
    assert spans(chunking.chunk_lines(lines_of(100), budget_tokens=500)) == [(1, 97), (98, 100)]


def test_prefers_blank_line():
    lines = lines_of(100)
    lines[59] = ""  # line 60 is blank, so line 61 may start a chunk
    assert chunking.chunk_lines(lines, budget_tokens=500)[0].end == 60


def test_prefers_boundary_over_blank_line():
    lines = lines_of(100)
    lines[59] = ""
    assert chunking.chunk_lines(lines, budget_tokens=500, boundaries={70})[0].end == 69


def test_boundary_in_front_half_is_ignored():
    assert chunking.chunk_lines(lines_of(100), budget_tokens=500, boundaries={20})[0].end == 97


def test_boundary_beats_later_blank_line():
    lines = lines_of(100)
    lines[89] = ""  # line 90 is blank
    assert chunking.chunk_lines(lines, budget_tokens=500, boundaries={55})[0].end == 54


def test_overlong_line_is_clipped():
    chunks = chunking.chunk_lines(["x" * 10000], budget_tokens=100)
    assert len(chunks) == 1
    assert chunks[0].chars <= 350
    assert chunks[0].lines[0].endswith("…[line truncated]")


def test_numbered():
    assert chunking.Chunk(9, 10, ("a", "b")).numbered() == "    9| a\n   10| b"
