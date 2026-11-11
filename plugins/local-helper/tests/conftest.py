import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep every test off the real usage log and config file."""
    monkeypatch.setenv("LOCAL_HELPER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LOCAL_HELPER_CONFIG", str(tmp_path / "no-config.json"))
    monkeypatch.delenv("LOCAL_HELPER_GATE", raising=False)
