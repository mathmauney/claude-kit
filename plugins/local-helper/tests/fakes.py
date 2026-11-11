import config
import ollama
import tools


class FakeChat:
    """Stands in for ollama.chat: records prompts and returns canned replies."""

    def __init__(self, replies=None, prompt_tokens=100, fail_on=()):
        self.calls = []
        self.replies = list(replies or [])
        self.prompt_tokens = prompt_tokens
        self.fail_on = set(fail_on)

    def __call__(self, model, system, prompt, num_ctx):
        n = len(self.calls)
        self.calls.append({"model": model, "system": system, "prompt": prompt, "num_ctx": num_ctx})
        if n in self.fail_on:
            raise ollama.LocalModelError("boom")
        pt = self.prompt_tokens
        if isinstance(pt, list):
            pt = pt[min(n, len(pt) - 1)]
        text = self.replies[n] if n < len(self.replies) else "answer %d" % n
        return ollama.Reply(text, model, pt, 10, 1.5)


def make(cfg_over=None, **fake):
    cfg = dict(config.DEFAULTS)
    cfg.update(cfg_over or {})
    logged = []
    chat = FakeChat(**fake)
    return tools.Ctx(cfg, chat, logged.append), chat, logged
