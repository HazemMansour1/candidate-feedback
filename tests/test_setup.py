"""Test setup through the CLI without real credentials or network access."""

import sys
from unittest.mock import AsyncMock, Mock

import pytest

from candidate_feedback import setup
from candidate_feedback.cli import main
from candidate_feedback.settings import Settings


@pytest.fixture
def wizard(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "setup", "--google"])
    monkeypatch.setattr(sys, "stdin", Mock(isatty=lambda: True))
    question = Mock()
    for name in ("select", "confirm", "password", "text", "checkbox", "path"):
        monkeypatch.setattr(setup.ask, name, Mock(return_value=question))

    monkeypatch.setattr(setup.auth, "import_client", Mock())
    monkeypatch.setattr(setup.auth, "interactive_login", Mock(return_value=True))
    monkeypatch.setattr(setup.mcp, "verify_workspace", AsyncMock())
    monkeypatch.setattr(setup, "find_spec", lambda _: True)

    monkeypatch.setattr(setup.webbrowser, "open", Mock())

    def run(*answers):
        question.unsafe_ask.side_effect = answers
        return main()

    return run


def test_interrupt(wizard):
    assert wizard("Gemini", KeyboardInterrupt()) == 130
    assert not setup.ENV.exists()


TRACKER = "https://docs.google.com/spreadsheets/u/3/d/example12345/edit"
GOOGLE = [TRACKER, "download.json"]


@pytest.mark.parametrize("mode", ["Gemini", "Qwen", "Hybrid"])
def test_clean_install(wizard, mode, capsys):
    args = {
        "Gemini": ["fictional-secret"],
        "Qwen": ["qwen3:8b"],
        "Hybrid": [["generate", "revise"], "fictional-secret", "qwen3:8b"],
    }
    previous = setup.auth.client_path()
    previous.parent.mkdir(parents=True)
    previous.write_text("unrelated")
    assert wizard(mode, *args[mode], *GOOGLE, True, False, False, True) == 0
    settings = Settings()
    assert settings.spreadsheet_id == "example12345" and settings.live_langfuse
    assert settings.generate_provider == ("qwen" if mode == "Qwen" else "gemini")
    assert settings.agent_provider == ("gemini" if mode == "Gemini" else "qwen")
    assert setup.auth.client_path() != previous and previous.read_text() == "unrelated"
    setup.auth.import_client.assert_called_once_with(setup.Path("download.json"))
    setup.auth.interactive_login.assert_called_once_with()
    setup.mcp.verify_workspace.assert_awaited_once_with("example12345", pair=True)
    if mode == "Qwen":
        setup.ask.password.assert_not_called()
        assert settings.gemini_api_key is None
    else:
        assert settings.gemini_api_key.get_secret_value() == "fictional-secret"
    output = capsys.readouterr().out
    assert "fictional-secret" not in output
    assert "uv run candidate-feedback start" in output
    assert "Demo" not in [c.value for c in setup.ask.select.call_args.kwargs["choices"]]


def test_existing_file_is_replaced_only_with_consent(wizard):
    original = "GEMINI_API_KEY=old-key\nFEEDBACK_SANITIZE_PROVIDER=gemini\n"
    setup.ENV.write_text(original)
    assert wizard(False) == 0
    assert setup.ENV.read_text() == original
    assert wizard(True, "Gemini", "new-key", *GOOGLE, False, False, True) == 0
    assert "old-key" not in setup.ENV.read_text()
    assert "SANITIZE_PROVIDER" not in setup.ENV.read_text()
    assert Settings().gemini_api_key.get_secret_value() == "new-key"
    assert next(setup.ENV.parent.glob(".env.backup-*")).read_text() == original


@pytest.mark.parametrize("action,code", [("cancel", 0), ("failure", 1)])
def test_no_partial_save(wizard, monkeypatch, action, code):
    before = b"FEEDBACK_PROVIDER=qwen\r\n"
    setup.ENV.write_bytes(before)
    monkeypatch.setattr(setup.gemini, "check_connection", Mock(side_effect=RuntimeError("Invalid")))
    assert wizard(True, "Gemini", "fake", *GOOGLE, False, action == "failure", False) == code
    assert setup.ENV.read_bytes() == before
    assert not list(setup.ENV.parent.glob(".env.*"))
    assert "FEEDBACK_GOOGLE_PROFILE" not in setup.os.environ


def test_google_failure(wizard):
    setup.mcp.verify_workspace.side_effect = RuntimeError("Google check failed")
    assert wizard("Qwen", "qwen3:8b", *GOOGLE) == 1
    assert not setup.ENV.exists()


def test_base_install_uses_cloud_extra(wizard, monkeypatch):
    monkeypatch.setattr(setup, "find_spec", lambda name: None)
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(setup.subprocess, "run", run)
    assert wizard("Qwen", "qwen3:8b", *GOOGLE, False, False, True) == 0
    cmd = run.call_args.args[0]
    assert "--isolated" in cmd and "cloud" in cmd
    assert cmd[-5:] == ["google-auth", "--pair", "--tracker", "example12345", "--login"]


@pytest.mark.parametrize("retry", [True, False])
def test_cancel_or_retry(wizard, retry):
    setup.auth.interactive_login.side_effect = [False, True]
    assert wizard("Qwen", "qwen3:8b", *GOOGLE, retry, False, False, True) == 0
    assert setup.ENV.exists() == retry
    assert setup.auth.interactive_login.call_count == 1 + retry


def test_conflicting_shell_key(wizard, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "old")
    assert wizard() == 1
    setup.auth.interactive_login.assert_not_called()
    assert not setup.ENV.exists()


def test_profile_does_not_use_legacy_keys(wizard, monkeypatch):
    from candidate_feedback.google_workspace import pairing

    monkeypatch.setenv("FEEDBACK_GOOGLE_PROFILE", "a" * 32)
    vault = Mock()
    vault.get_password.return_value = None
    assert pairing.saved_key(vault, "sheet") is None
    vault.get_password.assert_called_once_with(pairing.SERVICE, "a" * 32 + ":sheet")
    assert setup.auth.login_service() != setup.auth.SERVICE


@pytest.mark.parametrize(
    ("mode", "overrides", "local", "cloud"),
    [
        ("gemini", {}, set(), True),
        ("qwen", {}, {"qwen3:4b", "qwen3:8b"}, False),
        ("qwen", {"agent_provider": "gemini"}, {"qwen3:4b"}, True),
        ("gemini", {"agent_provider": "qwen"}, {"qwen3:8b"}, True),
    ],
)
def test_model_check_uses_only_selected_providers(monkeypatch, mode, overrides, local, cloud):
    from candidate_feedback.providers import ollama

    listing = Mock()
    listing.json.return_value = {"models": [{"name": name} for name in local]}
    request = Mock(return_value=listing)
    monkeypatch.setattr(ollama.httpx, "get", request)
    monkeypatch.setattr(setup.gemini, "check_connection", Mock())
    setup.check_models(Settings(provider=mode, **overrides))
    assert setup.gemini.check_connection.called == cloud
    assert request.called == bool(local)
    if local:
        request.assert_called_once_with(
            "http://127.0.0.1:11434/api/tags", trust_env=False, timeout=5
        )


@pytest.fixture
def composio_wizard(wizard, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "setup"])
    monkeypatch.setattr(setup, "check_models", Mock())
    monkeypatch.setattr(setup.automation, "pair", AsyncMock())
    return wizard


@pytest.mark.parametrize(
    ("mode", "config", "trace", "content"),
    [
        ("Gemini", ["fake-secret"], True, True),
        ("Hybrid", [["generate", "revise"], "fake-secret", "qwen3:8b"], True, False),
        ("Qwen", ["qwen3:8b"], False, False),
    ],
)
def test_unified_wizard_and_start(
    composio_wizard, mode, config, trace, content, monkeypatch, capsys
):
    account = "recruiter@example.com"
    trace_answers = [trace, content] if trace else [False]
    assert composio_wizard(mode, *config, account, TRACKER, *trace_answers, True) == 0
    settings = Settings()
    assert settings.composio_account == account
    assert settings.spreadsheet_id == "example12345"
    assert settings.live_langfuse is trace
    assert settings.live_trace_content is content
    assert settings.generate_provider == ("qwen" if mode == "Qwen" else "gemini")
    assert settings.agent_provider == ("gemini" if mode == "Gemini" else "qwen")
    assert setup.auth.profile()
    assert not setup.automation.CONFIG.exists()
    assert "FEEDBACK_GOOGLE_PROFILE" not in setup.os.environ
    setup.check_models.assert_called_once()
    setup.webbrowser.open.assert_called_once()
    assert "/copy?authuser=recruiter%40example.com" in setup.webbrowser.open.call_args.args[0]
    setup.automation.pair.assert_awaited_once_with(account, "example12345")
    setup.auth.import_client.assert_not_called()
    setup.ask.path.assert_not_called()
    output = capsys.readouterr().out
    assert "fake-secret" not in output and "JSON" not in output
    assert "uv run candidate-feedback start" in output

    monkeypatch.setattr(setup.automation, "start", Mock())
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "start"])
    assert main() == 0
    setup.automation.start.assert_called_once_with(False)
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "start", "--poll"])
    assert main() == 1


def test_invalid_model_stops_before_login(composio_wizard):
    setup.check_models.side_effect = RuntimeError("Check failed")
    assert composio_wizard("Gemini", "fake-secret") == 1
    setup.webbrowser.open.assert_not_called()
    setup.automation.pair.assert_not_called()
    assert not setup.ENV.exists()
    assert not list(setup.ENV.parent.glob(".env.*"))


def test_cancel_after_retry_keeps_previous_setup(composio_wizard):
    previous = b"FEEDBACK_PROVIDER=qwen\r\n"
    setup.ENV.write_bytes(previous)
    setup.automation.pair.side_effect = [
        ExceptionGroup("MCP", [RuntimeError("Sign-in failed")]),
        None,
    ]
    assert (
        composio_wizard(
            True, "Gemini", "fake-secret", "owner@example.com", TRACKER, True, False, False
        )
        == 0
    )
    assert setup.automation.pair.await_count == 2
    assert setup.ENV.read_bytes() == previous
    assert not setup.automation.CONFIG.exists()
    assert "FEEDBACK_GOOGLE_PROFILE" not in setup.os.environ


def test_pairing_inactive_copy_then_activation(wizard, monkeypatch, capsys):
    from contextlib import nullcontext

    from candidate_feedback.composio import connect
    from candidate_feedback.google_workspace import pairing

    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "setup"])
    monkeypatch.setattr(setup, "check_models", Mock())
    monkeypatch.setattr(connect, "session", lambda: nullcontext(object()))
    monkeypatch.setattr(setup.automation, "connections", AsyncMock(return_value={}))
    monkeypatch.setattr(setup.automation, "authorize", AsyncMock())
    monkeypatch.setattr(
        setup.automation, "verify", AsyncMock(return_value={"gmail": "a", "googlesheets": "b"})
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    key = "f" * 64
    marker = "CF1:" + pairing.sign(key, b"pair:example12345")
    read = AsyncMock(
        side_effect=[[[*setup.automation.HEADERS, "", "", "CF1:inactive"]], [[marker]]]
    )
    monkeypatch.setattr(setup.automation.ComposioWorkspace, "read", read)
    vault = Mock()
    vault.get_password.return_value = None
    monkeypatch.setattr(pairing, "credential_store", lambda: vault)
    monkeypatch.setattr(pairing, "getpass", lambda prompt: key)
    assert wizard("Gemini", "fake-secret", "owner@example.com", TRACKER, False, True) == 0
    profile = setup.auth.profile()
    assert connect.Store().service == f"{connect.SERVICE}.{profile}"
    vault.set_password.assert_called_once_with(pairing.SERVICE, profile + ":example12345", key)
    assert key not in setup.ENV.read_text()
    output = capsys.readouterr().out
    assert key not in output
    assert "Activate Automation" in output and "Advanced" in output and "unsafe" in output
    assert "unrelated permissions" in output and "Google Sheets" in output
    assert "fictional" not in output and "@example.com candidates" not in output
    setup.automation.authorize.assert_awaited_once()
    setup.automation.verify.assert_awaited_once()
    assert read.await_count == 2
