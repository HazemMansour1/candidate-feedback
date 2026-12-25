"""Desktop Google OAuth for the optional Gmail and Sheets MCP integration."""

import json
import os
from pathlib import Path

SCOPES = (
    "https://www.googleapis.com/auth/gmail.drafts.create",
    "https://www.googleapis.com/auth/gmail.drafts.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
)
SERVICE = "candidate-feedback.google"


def client_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config")
    return root / "candidate-feedback" / "google" / "credentials.json"


def desktop_flow(path: Path):
    """Validate the client locally before opening a browser or requesting a token."""
    from google_auth_oauthlib.flow import InstalledAppFlow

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


def access_token() -> str:
    """Exchange the stored refresh token for a short-lived, in-memory access token."""
    flow, vault = _local_client()
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    config = flow.client_config
    try:
        refresh = vault.get_password(SERVICE, config["client_id"])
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
        if not credentials.token or set(credentials.granted_scopes or SCOPES) != set(SCOPES):
            raise ValueError("Unexpected grant")
        if credentials.refresh_token and credentials.refresh_token != refresh:
            vault.set_password(SERVICE, config["client_id"], credentials.refresh_token)
    except Exception:
        raise RuntimeError(
            "Google token refresh failed. Check access or run google-auth --login."
        ) from None
    return credentials.token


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
            authorization_prompt_message=None,
            success_message="Google responded. Return to the terminal to check the result.",
            access_type="offline",
            prompt="select_account consent",
        )
        if not credentials.refresh_token or set(credentials.granted_scopes or SCOPES) != set(
            SCOPES
        ):
            raise ValueError("Unexpected grant")
        vault.set_password(SERVICE, credentials.client_id, credentials.refresh_token)
    except Exception:
        raise RuntimeError(
            "Could not complete Google login. Check account, consent and OS credential store."
        ) from None
    print("OK  Google refresh token saved in the OS credential store.")
