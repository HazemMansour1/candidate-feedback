"""Check provider selection without contacting either model service."""

import pytest
from pydantic import ValidationError

from candidate_feedback.settings import Settings

STEPS = ("sanitize", "generate", "evaluate", "revise", "agent")


def providers(settings):
    return [getattr(settings, f"{step}_provider") for step in STEPS]


@pytest.mark.parametrize("provider", ["qwen", "gemini"])
def test_global_provider(provider, monkeypatch):
    monkeypatch.setenv("FEEDBACK_PROVIDER", provider)
    settings = Settings(_env_file=None)
    assert providers(settings) == [provider] * 5
    assert providers(settings.local_only()) == ["qwen"] * 5


def test_hybrid_with_and_without_global_setting(tmp_path):
    path = tmp_path / ".env"
    path.write_text("FEEDBACK_GENERATE_PROVIDER=gemini\nFEEDBACK_REVISE_PROVIDER=gemini\n")
    expected = ["qwen", "gemini", "qwen", "gemini", "qwen"]
    assert providers(Settings(_env_file=path)) == expected
    assert providers(Settings(_env_file=path, provider="qwen")) == expected


def test_local_steps_override_cloud_default():
    settings = Settings(
        _env_file=None, provider="gemini", sanitize_provider="qwen", agent_provider="qwen"
    )
    assert providers(settings) == ["qwen", "gemini", "gemini", "gemini", "qwen"]


def test_invalid_provider():
    with pytest.raises(ValidationError, match="provider"):
        Settings(_env_file=None, provider="unknown")


def test_shell_overrides_dotenv(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("FEEDBACK_OLLAMA_MODEL=from-file\n", encoding="utf8")
    assert Settings().ollama_model == "from-file"
    monkeypatch.setenv("FEEDBACK_OLLAMA_MODEL", "from-shell")
    assert Settings().ollama_model == "from-shell"


@pytest.mark.parametrize(
    "url",
    ["https://example.com", "http://user:pass@localhost", "http://127.0.0.1/api?key=value"],
)
def test_only_local_ollama_origins(url):
    with pytest.raises(ValidationError, match="loopback"):
        Settings(ollama_host=url)
