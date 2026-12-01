import pytest

import config
import urllib.request

import tools

CFG = config.load()


def ollama_up(url, timeout=1):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + "/api/tags", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


pytestmark = [
    pytest.mark.ollama,
    pytest.mark.skipif(not ollama_up(CFG["ollama_url"]), reason="Ollama is not running"),
]

PY = '''import os

class Parser:
    def __init__(self):
        self.x = 1

    def parse(self, s):
        return s

def main():
    Parser().parse("x")
'''


def test_summarize_file_with_the_real_model(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(PY)
    out = tools.summarize_file(tools.make_ctx(CFG), str(f))
    assert "L3–9  class Parser" in out
    assert "[local %s · " % CFG["model"] in out
    assert not out.startswith("local model unavailable")
