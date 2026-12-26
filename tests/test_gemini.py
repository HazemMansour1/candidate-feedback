"""Verify key handling locally without contacting Google."""

import sys
from unittest.mock import Mock

import pytest

from candidate_feedback.cli import main
from candidate_feedback.providers.gemini import check_connection
from candidate_feedback.settings import Settings

httpx = pytest.importorskip("httpx")


def test_missing_key_never_calls_google(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    get = Mock()
    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        check_connection(Settings(_env_file=None))
    get.assert_not_called()


def test_key_is_private_and_env_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=example-only", encoding="utf8")
    settings = Settings()
    assert settings.gemini_api_key.get_secret_value() == "example-only"
    assert "example-only" not in repr(settings) + settings.model_dump_json()
    assert "gemini_api_key" not in settings.model_dump()
    monkeypatch.setenv("GEMINI_API_KEY", "env-only")
    assert Settings().gemini_api_key.get_secret_value() == "env-only"


@pytest.mark.parametrize("status", [200, 403])
def test_key_check_only_lists_models(status, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fictional-key")
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "check", "--gemini"])
    get = Mock(return_value=httpx.Response(status, text="fictional-key"))
    monkeypatch.setattr(httpx, "get", get)
    assert main() == int(status != 200)
    get.assert_called_once_with(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"pageSize": 1},
        headers={"x-goog-api-key": "fictional-key"},
        timeout=15,
        follow_redirects=False,
        trust_env=False,
    )
    output = capsys.readouterr()
    assert "fictional-key" not in output.out + output.err
