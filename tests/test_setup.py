"""Test setup through the CLI without real credentials or network access."""

import sys
from unittest.mock import AsyncMock, Mock

import pytest

from candidate_feedback import setup
from candidate_feedback.cli import main
from candidate_feedback.settings import Settings


@pytest.fixture
def wizard(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in list(setup.os.environ):
        if key.startswith("FEEDBACK_") or key == "GEMINI_API_KEY":
            monkeypatch.delenv(key)
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "setup"])
    monkeypatch.setattr(sys, "stdin", Mock(isatty=lambda: True))
    question = Mock()
    for name in ("select", "confirm", "password", "text", "checkbox"):
        monkeypatch.setattr(setup.ask, name, Mock(return_value=question))

    def run(*answers):
        question.unsafe_ask.side_effect = answers
        return main()

    return run


def test_demo_and_interrupt(wizard):
    assert wizard("Demo") == 0
    assert wizard("Gemini", KeyboardInterrupt()) == 130
    assert not setup.ENV.exists()


def test_cloud_replaces_overrides_and_keeps_other_settings(wizard, capsys, monkeypatch):
    setup.ENV.write_text(
        "# keep\nFEEDBACK_AGENT_PROVIDER=qwen\nFEEDBACK_GENERATE_TEMPERATURE=0.6\n"
    )
    check = Mock()
    monkeypatch.setattr(setup.gemini, "check_connection", check)
    assert wizard("Gemini", "fictional-secret", False, False, True, True) == 0
    check.assert_called_once()
    settings = Settings()
    assert settings.generate_temperature == 0.6
    assert settings.agent_provider == settings.sanitize_provider == "gemini"
    assert "# keep" in setup.ENV.read_text()
    assert settings.gemini_api_key.get_secret_value() == "fictional-secret"
    assert "fictional-secret" not in capsys.readouterr().out


def test_hybrid_reuses_key_and_configures_tracker(wizard, monkeypatch):
    verify = Mock()
    monkeypatch.setattr(setup, "_connect_google", verify)
    setup.ENV.write_text("GEMINI_API_KEY=existing\nFEEDBACK_SANITIZE_PROVIDER=gemini\n")
    link = "https://docs.google.com/spreadsheets/d/example12345/edit"
    assert (
        wizard("Hybrid", ["generate", "revise"], True, "qwen3:8b", True, link, True, False, True)
        == 0
    )
    settings = Settings()
    assert settings.generate_provider == settings.revise_provider == "gemini"
    assert settings.sanitize_provider == settings.agent_provider == "qwen"
    verify.assert_called_once_with("example12345")
    assert settings.spreadsheet_id == "example12345" and settings.live_langfuse
    setup.ask.password.assert_not_called()


def test_qwen_does_not_ask_for_key(wizard):
    assert wizard("Qwen", "qwen3:8b", False, False, False, True) == 0
    assert Settings().ollama_model == "qwen3:8b"
    setup.ask.password.assert_not_called()


@pytest.mark.parametrize("action,code", [("cancel", 0), ("failure", 1)])
def test_no_partial_save(wizard, monkeypatch, action, code):
    before = b"FEEDBACK_PROVIDER=qwen\r\n"
    setup.ENV.write_bytes(before)
    check = Mock(side_effect=RuntimeError("Invalid key"))
    monkeypatch.setattr(setup.gemini, "check_connection", check)
    assert wizard("Gemini", "fake", False, False, action == "failure", False) == code
    assert setup.ENV.read_bytes() == before
    assert not list(setup.ENV.parent.glob(".env.setup-*"))


@pytest.mark.parametrize("new", [True, False])
def test_google_sign_in_and_reuse(wizard, monkeypatch, tmp_path, new):
    target = tmp_path / "client.json"
    if not new:
        target.touch()
    monkeypatch.setattr(setup.auth, "client_path", lambda: target)
    copy = Mock()
    login = Mock()
    verify = AsyncMock()
    monkeypatch.setattr(setup.auth, "import_client", copy)
    monkeypatch.setattr(setup.auth, "interactive_login", login)
    monkeypatch.setattr(setup.mcp, "verify_workspace", verify)
    monkeypatch.setattr(setup, "find_spec", lambda name: True)
    monkeypatch.setattr(setup.ask, "path", setup.ask.text)
    answer = "download.json" if new else "reuse"
    assert wizard("Qwen", "qwen3:8b", True, "example12345", answer, False, False, True) == 0
    if new:
        copy.assert_called_once_with(setup.Path("download.json"))
        login.assert_called_once_with()
    else:
        copy.assert_not_called()
        login.assert_not_called()
    verify.assert_awaited_once_with("example12345")


def test_google_failure_keeps_previous_config(wizard, monkeypatch):
    before = b"FEEDBACK_SPREADSHEET_ID=original1234\n"
    setup.ENV.write_bytes(before)
    connect = Mock()
    monkeypatch.setattr(setup, "_connect_google", connect)
    assert wizard("Qwen", "qwen3:8b", True, "another12345", False, False, False) == 0
    connect.assert_called_once_with("another12345")
    assert setup.ENV.read_bytes() == before
    connect.reset_mock()
    connect.side_effect = RuntimeError("Google check failed")
    assert wizard("Qwen", "qwen3:8b", True, "another12345") == 1
    connect.assert_called_once_with("another12345")
    assert setup.ENV.read_bytes() == before


def test_base_install_uses_cloud_extra(wizard, tmp_path, monkeypatch):
    monkeypatch.setattr(setup.auth, "client_path", lambda: tmp_path)
    monkeypatch.setattr(setup, "find_spec", lambda name: None)
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(setup.subprocess, "run", run)
    assert wizard("Qwen", "qwen3:8b", True, "another12345", "login", False, False, True) == 0
    cmd = run.call_args.args[0]
    assert "--isolated" in cmd and "cloud" in cmd
    assert cmd[-4:] == ["google-auth", "--tracker", "another12345", "--login"]


def test_cancel_then_retry(wizard, monkeypatch):
    connect = Mock(side_effect=[False, True])
    monkeypatch.setattr(setup, "_connect_google", connect)
    assert (
        wizard(
            "Qwen", "qwen3:8b", True, "example12345", "Retry Google connection", False, False, True
        )
        == 0
    )
    assert connect.call_count == 2
    assert Settings().spreadsheet_id == "example12345"


def test_cancel_then_local_or_exit(wizard, monkeypatch):
    monkeypatch.setattr(setup, "_connect_google", Mock(return_value=False))
    assert wizard("Qwen", "qwen3:8b", True, "example12345", "Exit without saving") == 0
    assert not setup.ENV.exists()
    assert (
        wizard(
            "Qwen",
            "qwen3:8b",
            True,
            "example12345",
            "Continue with local drafts",
            False,
            False,
            True,
        )
        == 0
    )
    assert not Settings().spreadsheet_id
