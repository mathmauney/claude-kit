import json

import pytest

import config


def test_defaults_when_no_file_or_env(tmp_path):
    cfg = config.load({"LOCAL_HELPER_CONFIG": str(tmp_path / "missing.json")})
    assert cfg["model"] == "qwen3:14b"
    assert cfg["strong_model"] == "gpt-oss:20b"
    assert cfg["num_ctx"] == 32768
    assert cfg["gate_min_lines"] == 350
    assert cfg["glob_max_bytes"] == 2 * 1024 * 1024
    assert cfg["ollama_url"] == "http://localhost:11434"


def test_file_overrides_defaults_and_env_overrides_file(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"model": "phi4", "num_ctx": 16384, "bogus": 1}))
    env = {
        "LOCAL_HELPER_CONFIG": str(p),
        "LOCAL_HELPER_NUM_CTX": "8192",
        "LOCAL_HELPER_SECRET_GLOBS": "*.env, *.key",
        "LOCAL_HELPER_OLLAMA_URL": "http://h:1/",
    }
    cfg = config.load(env)
    assert cfg["model"] == "phi4"
    assert cfg["num_ctx"] == 8192
    assert cfg["secret_globs"] == ["*.env", "*.key"]
    assert cfg["ollama_url"] == "http://h:1"
    assert "bogus" not in cfg


def test_bad_json_and_bad_env_fall_back(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{not json")
    cfg = config.load({"LOCAL_HELPER_CONFIG": str(p), "LOCAL_HELPER_NUM_CTX": "lots"})
    assert cfg["num_ctx"] == 32768


def test_home_and_config_path(tmp_path):
    env = {"LOCAL_HELPER_HOME": str(tmp_path / "h"), "LOCAL_HELPER_CONFIG": str(tmp_path / "c.json")}
    assert config.home(env) == str(tmp_path / "h")
    assert config.config_path(env) == str(tmp_path / "c.json")
    assert config.home({}).endswith("local-helper")
    assert config.config_path({}).endswith("local-helper.json")


def test_resolve_model():
    cfg = dict(config.DEFAULTS)
    assert config.resolve_model(cfg, None) == "qwen3:14b"
    assert config.resolve_model(cfg, "default") == "qwen3:14b"
    assert config.resolve_model(cfg, "strong") == "gpt-oss:20b"
    assert config.resolve_model(cfg, "phi4") == "phi4"


@pytest.mark.parametrize("name,secret", [
    (".env", True), (".env.local", True), ("prod.env", True), ("server.KEY", True),
    ("cert.pem", True), ("id_rsa", True), ("my_secrets.txt", True),
    ("main.py", False), ("environment.py", False),
])
def test_is_secret(name, secret):
    assert config.is_secret("/x/" + name, config.DEFAULTS) is secret


def test_norm_path_is_absolute_and_stable(tmp_path):
    import os
    assert os.path.isabs(config.norm_path("a.py"))
    assert config.norm_path(str(tmp_path / "x" / ".." / "a.py")) == config.norm_path(str(tmp_path / "a.py"))


def test_file_max_bytes_default():
    assert config.DEFAULTS["file_max_bytes"] == 2 * 1024 * 1024
