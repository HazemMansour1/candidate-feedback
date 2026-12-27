"""Exercise OAuth without contacting Google or writing to a real password vault."""

import json
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from candidate_feedback.google_workspace import auth as auth

keyring = pytest.importorskip("keyring")
pytest.importorskip("google_auth_oauthlib")


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "credentials.json"
    data = {
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "test.apps.googleusercontent.com",
        "client_secret": "fake-secret",
        "redirect_uris": ["http://localhost"],
    }
    path.write_text(json.dumps({"installed": data}))
    monkeypatch.setattr(auth, "client_path", lambda: path)
    return path


@pytest.fixture
def vault(monkeypatch):
    class Vault:
        __module__ = "keyring.backends.Windows"
        set_password = Mock()

    store = Vault()
    monkeypatch.setattr(keyring, "get_keyring", lambda: store)
    return store


def test_local_check(client, vault, monkeypatch, capsys):
    flow = auth.desktop_flow(client)
    assert flow.autogenerate_code_verifier
    assert set(flow.oauth2session.scope) == set(auth.SCOPES)
    assert not any(s.endswith(("gmail.send", "gmail.compose")) for s in auth.SCOPES)
    login = Mock()
    monkeypatch.setattr(type(flow), "run_local_server", login)
    auth.configure_google(login=False)
    login.assert_not_called()
    vault.set_password.assert_not_called()
    assert "fake-secret" not in capsys.readouterr().out


@pytest.mark.parametrize("invalid", ["{}", "malformed", '{"web": {}}', '{"installed": null}'])
def test_invalid_client(client, invalid):
    client.write_text(invalid)
    with pytest.raises(ValueError, match="invalid Google"):
        auth.desktop_flow(client)


def test_untrusted_endpoint(client):
    client.write_text(client.read_text().replace("oauth2.googleapis.com", "example.org"))
    with pytest.raises(ValueError, match="invalid Google"):
        auth.desktop_flow(client)


def test_login(client, vault, monkeypatch, capsys):
    response = SimpleNamespace(
        client_id="test", refresh_token="fake-token", granted_scopes=auth.SCOPES
    )
    monkeypatch.setattr(auth, "_login_browser", lambda: "feedback-chrome")
    login = Mock(return_value=response)
    monkeypatch.setattr(type(auth.desktop_flow(client)), "run_local_server", login)
    auth.configure_google(login=True)
    assert login.call_args.kwargs["browser"] == "feedback-chrome"
    assert login.call_args.kwargs["host"] == "127.0.0.1"
    vault.set_password.assert_called_once_with(auth.SERVICE, "test", "fake-token")
    assert "fake-token" not in capsys.readouterr().out


@pytest.mark.parametrize("scopes", [[], ["unexpected"], auth.SCOPES[:-1]])
def test_unexpected_grant(client, vault, monkeypatch, scopes):
    response = SimpleNamespace(refresh_token="fake-token", granted_scopes=scopes)
    monkeypatch.setattr(
        type(auth.desktop_flow(client)), "run_local_server", Mock(return_value=response)
    )
    with pytest.raises(RuntimeError, match="Could not complete"):
        auth.configure_google(login=True)
    vault.set_password.assert_not_called()


def test_missing_login(client, vault):
    vault.get_password = Mock(return_value=None)
    with pytest.raises(RuntimeError, match="Sign in"):
        auth.access_token()


def test_refresh(client, vault, monkeypatch):
    from google.oauth2.credentials import Credentials

    vault.get_password = Mock(return_value="test-refresh")

    def refresh(self, request):
        assert self.refresh_token == "test-refresh"
        assert self.scopes == auth.SCOPES
        self.token = "test-access"

    monkeypatch.setattr(Credentials, "refresh", refresh)
    assert auth.access_token() == "test-access"
    vault.set_password.assert_not_called()


def test_import_desktop_client_without_overwriting(client, tmp_path, monkeypatch):
    dest = tmp_path / "private" / "credentials.json"
    monkeypatch.setattr(auth, "client_path", lambda: dest)
    auth.import_client(client)
    assert json.loads(dest.read_bytes()) == json.loads(client.read_bytes())
    with pytest.raises(FileExistsError):
        auth.import_client(client)


def test_login_worker_cannot_reenter_cli(monkeypatch, tmp_path, capsys):
    # Run the real worker with no credentials. Even a terminal-like stdin must
    # reach OAuth configuration once and exit without spawning another wizard.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(auth, "_cancel_key", lambda: nullcontext(lambda: False))
    start = subprocess.Popen
    calls = []

    def launch(command, **kwargs):
        calls.append(command)
        assert command[1:] == ["-m", "candidate_feedback.google_workspace.auth", "--login"]
        return start(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    assert not auth.interactive_login()
    assert len(calls) == 1
    assert capsys.readouterr().out.count("Complete Google sign-in") == 1


def test_cancel_closes_login_worker(monkeypatch):
    monkeypatch.setattr(auth, "_cancel_key", lambda: nullcontext(lambda: True))
    child = Mock()
    child.poll.return_value = None
    launch = Mock(return_value=nullcontext(child))
    monkeypatch.setattr(subprocess, "Popen", launch)
    assert not auth.interactive_login()
    launch.assert_called_once()
    child.kill.assert_called_once()
    child.wait.assert_called_once()
