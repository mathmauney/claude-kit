import json

import httpx
import pytest

import ollama


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def call(handler, model="qwen3:14b"):
    return ollama.chat(model, "sys", "hi", num_ctx=4096, timeout=5, url="http://x:1", client=client_for(handler))


def test_chat_sends_request_and_parses_reply():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"message": {"content": "<think>\n</think>\n\nhello"},
                                         "prompt_eval_count": 120, "eval_count": 7})

    reply = call(handler)
    assert reply.text == "hello"
    assert (reply.prompt_tokens, reply.output_tokens, reply.model) == (120, 7, "qwen3:14b")
    assert seen["url"] == "http://x:1/api/chat"
    assert seen["body"]["stream"] is False
    assert seen["body"]["options"] == {"num_ctx": 4096}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys\n/no_think"}
    assert seen["body"]["messages"][1] == {"role": "user", "content": "hi"}
    assert seen["body"]["think"] is False


def test_no_think_only_for_qwen():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"message": {"content": "ok"}})

    reply = call(handler, model="gpt-oss:20b")
    assert seen["body"]["messages"][0]["content"] == "sys"
    assert "think" not in seen["body"]
    assert (reply.prompt_tokens, reply.output_tokens) == (0, 0)


def test_http_error_raises():
    with pytest.raises(ollama.LocalModelError, match="HTTP 500"):
        call(lambda req: httpx.Response(500, text="model not found"))


def test_unreachable_raises():
    def handler(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(ollama.LocalModelError, match="cannot reach Ollama"):
        call(handler)


def test_timeout_raises():
    def handler(req):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ollama.LocalModelError, match="timed out"):
        call(handler)


def test_bad_reply_raises():
    with pytest.raises(ollama.LocalModelError, match="unexpected reply"):
        call(lambda req: httpx.Response(200, content=b"nope"))


def test_null_content_raises():
    with pytest.raises(ollama.LocalModelError, match="unexpected reply"):
        call(lambda req: httpx.Response(200, json={"message": {"content": None}}))


def test_list_body_raises():
    with pytest.raises(ollama.LocalModelError, match="unexpected reply"):
        call(lambda req: httpx.Response(200, json=[1]))


def test_non_numeric_token_count_raises():
    with pytest.raises(ollama.LocalModelError, match="unexpected reply"):
        call(lambda req: httpx.Response(200, json={"message": {"content": "ok"}, "prompt_eval_count": "x"}))


def test_malformed_url_raises():
    with pytest.raises(ollama.LocalModelError):
        ollama.chat("qwen3:14b", "sys", "hi", num_ctx=4096, timeout=5, url="http://[::1:1", client=httpx.Client())
