"""Interactive configuration for a checkout of candidate-feedback."""

import asyncio
import os
import shutil
import subprocess
import sys
import webbrowser
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from uuid import uuid4

import questionary as ask
from dotenv import set_key
from pydantic import EmailStr, TypeAdapter, ValidationError
from rich.console import Console
from rich.table import Table

from candidate_feedback.composio import automation
from candidate_feedback.google_workspace import auth, mcp
from candidate_feedback.providers import gemini
from candidate_feedback.providers.llm import check_models
from candidate_feedback.settings import LOCAL_AGENT_MODEL, STEPS, Settings

ENV = Path(".env")
console = Console()


PERSONAL_SETUP = (
    "https://console.cloud.google.com/auth/overview/personal"
    "?apis=ws%2Cwsmcp%2Ctasksmcp&clientType=desktop&isAgent=true"
)


def _connect_google(tracker) -> bool:
    console.print("Google credentials guide with screenshots: docs/google-credentials.md")
    console.print("Optional Google personal setup:", PERSONAL_SETUP, soft_wrap=True)
    console.print("Use your Desktop OAuth JSON. Sign in with the account you authorized.")
    source = Path(
        ask.path("Path to the downloaded JSON").unsafe_ask().strip().strip('"')
    ).expanduser()
    auth.import_client(source)
    while not _verify_google(tracker):
        if not ask.confirm("Retry Google sign-in?", default=True).unsafe_ask():
            return False
    return True


def _verify_google(tracker):
    console.print("Google 403? Press Q here and check the test email in step 3 of the guide.")
    console.print("Connecting to Google to check Gmail tools and tracker headers…")
    # A fresh base install can use the cloud extra without changing the running environment.
    if not all(find_spec(name) for name in ("google_auth_oauthlib", "keyring", "mcp")):
        command = [
            "uv",
            "run",
            "--locked",
            "--isolated",
            "--extra",
            "cloud",
            "candidate-feedback",
            "google-auth",
            "--pair",
            "--tracker",
            tracker,
            "--login",
        ]
        result = subprocess.run(command)
        if result.returncode == 130:
            return False
        if result.returncode:
            raise RuntimeError("Google setup failed. Your .env was not changed.")
        return True
    if not auth.interactive_login():
        return False
    asyncio.run(mcp.verify_workspace(tracker, pair=True))
    return True


def _stage(folder, changes):
    staged = Path(folder) / ".env"
    staged.touch(mode=0o600)
    for key, value in changes.items():
        set_key(staged, key, value, quote_mode="auto")
    return staged


def _save(changes):
    # Stage edits privately. Cancellation or a failed check leaves .env untouched.
    with TemporaryDirectory(dir=".", prefix=".env.setup-") as folder:
        staged = _stage(folder, changes)
        settings = Settings(_env_file=staged)
        if not settings.composio_account:
            if settings.cloud_steps:
                gemini.validate_key(settings)
            if ask.confirm(
                "Check API key or local model availability now?", default=True
            ).unsafe_ask():
                check_models(settings)
        if not ask.confirm("Save these settings to .env?", default=False).unsafe_ask():
            return False
        if ENV.exists():
            backup = Path(".env.backup-" + uuid4().hex[:8])
            shutil.copy2(ENV, backup)
            console.print(f"Previous settings backed up to {backup}. Keep this file private.")
        staged.replace(ENV)
        return True


def _email(value):
    try:
        return str(TypeAdapter(EmailStr).validate_python(value.strip())).lower()
    except ValidationError:
        raise ValueError("Enter a valid Google email address.") from None


def _connect_composio(account, tracker):
    console.print("Sign in to Composio. Connect only Gmail and Google Sheets.")
    console.print(
        "Allow reading and creating Gmail drafts and viewing and editing Sheets. "
        "Leave unrelated permissions unchecked."
    )
    console.print("Google may bundle broader access. Review each request before continuing.")
    while True:
        try:
            asyncio.run(automation.pair(account, tracker))
            return True
        except (ExceptionGroup, RuntimeError, ValueError, OSError) as exc:
            # MCP wraps errors in task groups. Never show raw OAuth requests.
            while isinstance(exc, ExceptionGroup):
                exc = exc.exceptions[0]
            if isinstance(exc, EOFError):
                raise EOFError from None
            message = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
            console.print("Composio connection failed.", message, markup=False)
            if not ask.confirm(
                "Retry with the same account and tracker?", default=True
            ).unsafe_ask():
                return False


def _setup(*, google=False, account=None, tracker=None):
    console.print("[bold cyan]Candidate Feedback  /  Setup[/]")
    if (
        ENV.exists()
        and not ask.confirm(
            "Start fresh? Saving will back up and replace .env without importing old settings.",
            default=False,
        ).unsafe_ask()
    ):
        return
    conflicts = [k for k in os.environ if k.startswith("FEEDBACK_") or k == "GEMINI_API_KEY"]
    if conflicts:
        raise ValueError("Unset conflicting shell variables before setup: " + ", ".join(conflicts))
    mode = ask.select(
        "1. Choose a mode",
        choices=[
            ask.Choice("Gemini  | Cloud, requires an API key", value="Gemini"),
            ask.Choice("Qwen    | Local, requires Ollama", value="Qwen"),
            ask.Choice("Hybrid  | Choose a provider for each step", value="Hybrid"),
        ],
    ).unsafe_ask()
    cloud = set(STEPS) if mode == "Gemini" else set()
    if mode == "Hybrid":
        selected = {"generate", "revise"}
        cloud = set(
            ask.checkbox(
                "Select Gemini steps. The others use Qwen.",
                choices=[ask.Choice(s, checked=s in selected) for s in STEPS],
                validate=lambda items: (
                    True if 0 < len(items) < len(STEPS) else "Choose 1 to 4 steps."
                ),
            ).unsafe_ask()
        )
    changes = {"FEEDBACK_PROVIDER": "gemini" if mode == "Gemini" else "qwen"}
    if mode == "Hybrid":
        for step in sorted(cloud):
            changes[f"FEEDBACK_{step.upper()}_PROVIDER"] = "gemini"

    console.print("[bold]2. Configure models[/]")
    if cloud:
        console.print(
            "Gemini receives the inputs for the steps you select. "
            "Keep personal and confidential data out of unpaid Gemini."
        )
        if "sanitize" in cloud:
            console.print("[yellow]This includes raw interview notes.[/]")
        console.print("https://aistudio.google.com/apikey  -  Stored in plaintext in .env")
        key = ask.password("Your Gemini API key", validate=lambda k: bool(k.strip())).unsafe_ask()
        changes["GEMINI_API_KEY"] = key.strip()
    if set(STEPS[:-1]) - cloud:
        changes["FEEDBACK_OLLAMA_MODEL"] = (
            ask.text("Ollama model", default="qwen3:8b", validate=lambda s: bool(s.strip()))
            .unsafe_ask()
            .strip()
        )
    if "agent" not in cloud:
        console.print(f"The local draft agent requires {LOCAL_AGENT_MODEL}.")

    if not google:
        # Check models before requesting OAuth access or a one-time pairing key.
        with TemporaryDirectory(dir=".", prefix=".env.setup-") as folder:
            check_models(Settings(_env_file=_stage(folder, changes)))

    console.print("[bold]3. Connect Google Sheets and Gmail[/]")
    copy_url = f"https://docs.google.com/spreadsheets/d/{automation.TEMPLATE_ID}/copy"
    if not google:
        account = _email(account or ask.text("Google email for both services").unsafe_ask())
        copy_url += "?" + urlencode({"authuser": account})
        changes["FEEDBACK_COMPOSIO_ACCOUNT"] = account
    if not tracker:
        console.print("Make a private copy of the hiring tracker and keep it open.")
        console.print(copy_url, soft_wrap=True, markup=False)
        if not google:
            webbrowser.open(copy_url)
        tracker = ask.text("Your copy's spreadsheet URL or ID").unsafe_ask()
    tracker = automation.tracker_id(tracker)
    console.print("The agent saves Gmail drafts for your review. It never sends email.")
    console.print("Sign-in credentials and pairing keys go in the OS credential store.")
    profile = uuid4().hex
    os.environ["FEEDBACK_GOOGLE_PROFILE"] = profile
    try:
        connected = _connect_google(tracker) if google else _connect_composio(account, tracker)
        if not connected:
            console.print("Setup cancelled. .env unchanged.")
            return
    finally:
        os.environ.pop("FEEDBACK_GOOGLE_PROFILE", None)
    changes["FEEDBACK_GOOGLE_PROFILE"] = profile
    changes["FEEDBACK_SPREADSHEET_ID"] = tracker
    trace = ask.confirm(
        "4. Enable local Langfuse tracing? Requires Docker.", default=False
    ).unsafe_ask()
    changes["FEEDBACK_LIVE_LANGFUSE"] = str(trace).lower()
    if trace:
        console.print(
            "Detailed traces cover all applications. "
            "Recognized first names, application IDs and email addresses are masked."
        )
        content = ask.confirm(
            "Include interview notes, removed remarks and drafts in local traces?",
            default=False,
        ).unsafe_ask()
        changes["FEEDBACK_LIVE_TRACE_CONTENT"] = str(content).lower()
    table = Table("Step", "Provider", title="5. Review settings")
    for step in STEPS:
        table.add_row(step, "Gemini" if step in cloud else "Qwen")
    table.add_row("Connection", "Google OAuth" if google else f"Composio ({account})")
    table.add_row("Tracker", tracker)
    detail = (
        "With redacted content"
        if changes.get("FEEDBACK_LIVE_TRACE_CONTENT") == "true"
        else "Metrics only"
    )
    table.add_row("Langfuse", detail if trace else "Disabled")
    console.print(table)
    if not _save(changes):
        console.print("Cancelled. .env unchanged.")
        return
    console.print("[green]Saved .env[/]. Restart any running webhook to apply changes.")
    if not shutil.which("cloudflared"):
        console.print("Install cloudflared before starting the webhook.")
        console.print(
            "https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/",
            soft_wrap=True,
        )
    if trace:
        console.print("Start Docker before running the app. See integrations/langfuse/README.md")
    console.print("uv run candidate-feedback start")


def setup(*, google=False, account=None, tracker=None):
    if not sys.stdin.isatty():
        raise RuntimeError("Run setup in an interactive terminal.")
    try:
        _setup(google=google, account=account, tracker=tracker)
    except (KeyboardInterrupt, EOFError):
        console.print("Cancelled. .env unchanged.")
        return 130
    return 0
