"""Desktop Google OAuth for the optional Gmail and Sheets MCP integration."""

import json
import os
import re
import subprocess
import sys
import webbrowser
from contextlib import contextmanager
from pathlib import Path

from dotenv import dotenv_values

SCOPES = (
    "https://www.googleapis.com/auth/gmail.drafts.create",
    "https://www.googleapis.com/auth/gmail.drafts.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
)
SERVICE = "candidate-feedback.google"


def profile() -> str:
    value = os.environ.get("FEEDBACK_GOOGLE_PROFILE")
    if value is None:
        value = dotenv_values(".env", interpolate=False).get("FEEDBACK_GOOGLE_PROFILE", "")
    if value and not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid Google profile.")
    return value or ""


def login_service():
    name = profile()
    return f"{SERVICE}.{name}" if name else SERVICE


def client_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config")
    return root / "candidate-feedback" / "google" / profile() / "credentials.json"


def _desktop_client(path: Path):
    """Validate the client locally before opening a browser or requesting a token."""
    try:
        client = json.loads(path.read_bytes())["installed"]
        valid = (
            client["auth_uri"]
            in (
                "https://accounts.google.com/o/oauth2/auth",
                "https://accounts.google.com/o/oauth2/v2/auth",
            )
            and client["token_uri"] == "https://oauth2.googleapis.com/token"
            and client["client_id"].endswith(".apps.googleusercontent.com")
            and client["client_secret"].strip()
            and "http://localhost" in client["redirect_uris"]
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ValueError("Missing or invalid Google desktop credentials. Check credentials.json.")
    return client


def import_client(source: Path) -> None:
    """Copy only validated desktop credentials, never overwrite a saved client."""
    client = _desktop_client(source)
    target = client_path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump({"installed": client}, stream)


def desktop_flow(path: Path):
    from google_auth_oauthlib.flow import InstalledAppFlow

    client = _desktop_client(path)
    return InstalledAppFlow.from_client_config(
        {"installed": client}, scopes=SCOPES, autogenerate_code_verifier=True
    )


def credential_store():
    """Use the operating system credential store for local secrets."""
    try:
        import keyring

        vault = keyring.get_keyring()
        if type(vault).__module__ not in {
            "keyring.backends.Windows",
            "keyring.backends.macOS",
            "keyring.backends.SecretService",
        }:
            raise RuntimeError("A supported OS credential store is required.")
    except ImportError:
        raise RuntimeError("Install the integrations extra to use the credential store.") from None

    return vault


def _local_client():
    """Only explicit login starts OAuth. Never print callback URLs or token values."""
    vault = credential_store()
    flow = desktop_flow(client_path())
    return flow, vault


def _check_grant(credentials) -> None:
    # Google can omit scope when the requested and granted sets are identical.
    scopes = credentials.granted_scopes
    if scopes is not None and set(scopes) != set(SCOPES):
        raise ValueError("Unexpected grant")


def access_token() -> str:
    """Exchange the stored refresh token for a short-lived, in-memory access token."""
    flow, vault = _local_client()
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    config = flow.client_config
    try:
        refresh = vault.get_password(login_service(), config["client_id"])
    except Exception:
        raise RuntimeError("Unable to read the OS credential store.") from None
    if not refresh:
        raise RuntimeError("Sign in with google-auth --login first.")
    credentials = Credentials(
        None,
        refresh_token=refresh,
        token_uri=config["token_uri"],
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        scopes=SCOPES,
    )
    try:
        credentials.refresh(Request())
        _check_grant(credentials)
        if not credentials.token:
            raise ValueError("Unexpected grant")
        if credentials.refresh_token and credentials.refresh_token != refresh:
            vault.set_password(login_service(), config["client_id"], credentials.refresh_token)
    except Exception:
        raise RuntimeError(
            "Google token refresh failed. Check access or run google-auth --login."
        ) from None
    return credentials.token


def _login_browser() -> str | None:
    """Prefer installed Chrome on Windows, otherwise use the system browser."""
    if os.name == "nt":
        for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(name)
            if root:
                chrome = Path(root) / "Google/Chrome/Application/chrome.exe"
                if chrome.is_file():
                    webbrowser.register(
                        "feedback-chrome",
                        None,
                        webbrowser.BackgroundBrowser([str(chrome), "--new-window", "%s"]),
                    )
                    return "feedback-chrome"
    return None


def configure_google(*, login: bool) -> None:
    """Only explicit login starts OAuth."""
    flow, vault = _local_client()
    print("OK  Google desktop client loaded and OS credential store detected.")
    if not login:
        print("Local check only. No Google sign-in or token request.")
        return

    print("Select the dedicated project account in the browser.", flush=True)
    try:
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            timeout_seconds=180,
            browser=_login_browser(),
            authorization_prompt_message=None,
            success_message="Google responded. Return to the terminal to check the result.",
            access_type="offline",
            prompt="select_account consent",
        )
        _check_grant(credentials)
        if not credentials.refresh_token:
            raise ValueError("Unexpected grant")
        vault.set_password(login_service(), credentials.client_id, credentials.refresh_token)
    except Exception:
        raise RuntimeError(
            "Could not complete Google login. Check account, consent and OS credential store."
        ) from None
    print("OK  Google refresh token saved in the OS credential store.")


@contextmanager
def _cancel_key():
    """Read a single key without Enter and restore the terminal on exit."""
    if os.name == "nt":
        import msvcrt

        yield lambda: msvcrt.kbhit() and msvcrt.getwch() in ("\x1b", "q", "Q")
    else:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            yield (
                lambda: (
                    bool(select.select([fd], [], [], 0)[0])
                    and os.read(fd, 1) in (b"\x1b", b"q", b"Q")
                )
            )
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def interactive_login() -> bool:
    """Keep Google's blocking callback listener in a disposable child process."""
    print("Complete Google sign-in in the browser. Press Esc or Q here to cancel.", flush=True)
    # Windows can report DEVNULL as a terminal. Never re-enter CLI dispatch here.
    command = [sys.executable, "-m", "candidate_feedback.google_workspace.auth", "--login"]
    with _cancel_key() as cancelled, subprocess.Popen(command, stdin=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None:
                if cancelled():
                    return False
                try:
                    child.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
            return child.returncode == 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


if __name__ == "__main__" and sys.argv[1:] == ["--login"]:
    try:
        configure_google(login=True)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
