"""One non-streaming chat call to Ollama's /api/chat."""
import re
import time
from dataclasses import dataclass

import httpx

THINK = re.compile(r"<think>.*?</think>", re.S)


class LocalModelError(Exception):
    """Ollama was unreachable, timed out, or replied with an error."""


@dataclass
class Reply:
    text: str
    model: str
    prompt_tokens: int
    output_tokens: int
    secs: float


def chat(model, system, prompt, *, num_ctx, timeout, url, client=None):
    qwen = model.lower().startswith("qwen")
    if qwen:
        system = system + "\n/no_think"  # for Ollama versions that ignore the think flag
    body = {
        "model": model,
        "stream": False,
        "options": {"num_ctx": num_ctx},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    if qwen:
        # Newer Ollama ignores /no_think and reasons into message.thinking unless told not to.
        body["think"] = False
    own = client is None
    client = client or httpx.Client(timeout=timeout, trust_env=False)
    t0 = time.monotonic()
    try:
        resp = client.post(f"{url}/api/chat", json=body, timeout=timeout)
    except httpx.TimeoutException as e:
        raise LocalModelError(f"timed out after {timeout}s") from e
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise LocalModelError(f"cannot reach Ollama at {url} ({e.__class__.__name__})") from e
    finally:
        if own:
            client.close()
    if resp.status_code >= 400:
        raise LocalModelError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        data = resp.json()
        text = data["message"]["content"]
        if not isinstance(text, str):
            raise TypeError("content is not a string")
        return Reply(
            text=THINK.sub("", text).strip(),
            model=model,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            output_tokens=int(data.get("eval_count") or 0),
            secs=round(time.monotonic() - t0, 2),
        )
    except (ValueError, KeyError, TypeError) as e:
        raise LocalModelError("unexpected reply from Ollama") from e
