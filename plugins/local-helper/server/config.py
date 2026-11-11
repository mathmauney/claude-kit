"""local-helper settings: defaults <- ~/.claude/local-helper.json <- LOCAL_HELPER_* env vars.

Standard library only and Python 3.7 compatible: the Read gate hook imports it.
"""
import fnmatch
import json
import os

DEFAULTS = {
    "model": "qwen3:14b",
    "strong_model": "gpt-oss:20b",
    "num_ctx": 32768,
    "timeout_s": 120,
    "gate_min_lines": 350,
    "glob_max_files": 50,
    "glob_max_bytes": 2 * 1024 * 1024,
    "file_max_bytes": 2 * 1024 * 1024,
    "secret_globs": ["*.env", ".env*", "*.key", "*.pem", "id_*", "*secret*"],
    "ollama_url": "http://localhost:11434",
}


def config_path(env=None):
    env = os.environ if env is None else env
    return env.get("LOCAL_HELPER_CONFIG") or os.path.join(
        os.path.expanduser("~"), ".claude", "local-helper.json")


def home(env=None):
    env = os.environ if env is None else env
    return env.get("LOCAL_HELPER_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude", "local-helper")


def _cast(default, raw):
    if isinstance(default, int):
        return int(raw)
    if isinstance(default, list):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return raw


def load(env=None):
    env = os.environ if env is None else env
    cfg = dict(DEFAULTS)
    try:
        with open(config_path(env), encoding="utf-8") as f:
            data = json.load(f)
        for key, value in data.items():
            if key in DEFAULTS:
                cfg[key] = value
    except (OSError, ValueError, AttributeError):
        pass
    for key, default in DEFAULTS.items():
        raw = env.get("LOCAL_HELPER_" + key.upper())
        if raw:
            try:
                cfg[key] = _cast(default, raw)
            except ValueError:
                pass
    cfg["ollama_url"] = str(cfg["ollama_url"]).rstrip("/")
    return cfg


def resolve_model(cfg, choice=None):
    if not choice or choice == "default":
        return cfg["model"]
    if choice == "strong":
        return cfg["strong_model"]
    return choice


def is_secret(path, cfg):
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, pattern.lower()) for pattern in cfg["secret_globs"])


def norm_path(path):
    return os.path.normcase(os.path.abspath(path))
