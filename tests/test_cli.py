import socket
import sys

from candidate_feedback.cli import main
from candidate_feedback.settings import Settings


def test_check_is_offline_and_does_not_modify_existing_data(tmp_path, monkeypatch, capsys):
    def block_network(*args, **kwargs):
        raise AssertionError("The environment check attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", block_network)
    monkeypatch.setattr(socket, "getaddrinfo", block_network)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("FEEDBACK_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "check"])
    existing = tmp_path / "existing.sqlite"
    existing.write_bytes(b"preserve me")
    assert main() == 0
    assert "SQLite checkpoint restored" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"preserve me"


def test_invalid_preview_does_not_echo_input(tmp_path, monkeypatch, capsys):
    event = tmp_path / "invalid.json"
    event.write_text('{"interview_notes":"private-text"}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "preview", str(event)])
    assert main() == 1
    output = capsys.readouterr()
    assert "Check failed" in output.err
    assert "private-text" not in output.err + output.out


def test_settings_can_be_overridden(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("FEEDBACK_SHEET_TAB=Demo\n", encoding="utf-8")
    monkeypatch.delenv("FEEDBACK_SHEET_TAB", raising=False)
    assert Settings().sheet_tab == "Demo"
    monkeypatch.setenv("FEEDBACK_SHEET_TAB", "Applications")
    assert Settings().sheet_tab == "Applications"
