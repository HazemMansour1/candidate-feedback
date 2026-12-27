"""Interactive configuration for a checkout of candidate-feedback."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import questionary as ask
from dotenv import set_key
from rich.console import Console
from rich.table import Table

from candidate_feedback.google_workspace import auth, mcp
from candidate_feedback.providers import gemini
from candidate_feedback.settings import Settings

STEPS = ("sanitize", "generate", "evaluate", "revise", "agent")
ENV = Path(".env")
console = Console()


def _check_models(settings, cloud):
    if cloud:
        gemini.check_connection(settings)
        console.print("Gemini key accepted.")
    if len(cloud) < len(STEPS):
        host = settings.ollama_host
        if host.host not in {"localhost", "127.0.0.1", "[::1]"}:
            raise ValueError("Use a local Ollama host.")
        try:
            with httpx.Client(trust_env=False, timeout=5) as client:
                response = client.get(str(host).rstrip("/") + "/api/tags")
                response.raise_for_status()
                models = {item["name"] for item in response.json()["models"]}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise RuntimeError("Could not list local models. Start Ollama and retry.") from None
        required = {settings.ollama_model} if set(STEPS[:-1]) - cloud else set()
        if "agent" not in cloud:
            required.add("qwen3:8b")
        if required - models:
            raise RuntimeError("Missing Ollama models: " + ", ".join(sorted(required - models)))
        console.print("Local models available.")


PERSONAL_SETUP = (
    "https://console.cloud.google.com/auth/overview/personal"
    "?apis=ws%2Cwsmcp%2Ctasksmcp&clientType=desktop&isAgent=true"
)


def _connect_google(tracker) -> bool:
    console.print("Personal Gmail? Open Google's one-page setup:", PERSONAL_SETUP, soft_wrap=True)
    console.print(
        "Create or select a project, name the Desktop app and keep AI agent selected. "
        "Review Google's terms and download the client JSON. Sign in with that same account. "
        "Already have a Desktop client? Use its JSON below."
    )
    source = Path(
        ask.path("Path to the downloaded JSON").unsafe_ask().strip().strip('"')
    ).expanduser()
    auth.import_client(source)
    while not _verify_google(tracker):
        if not ask.confirm("Retry Google sign-in?", default=True).unsafe_ask():
            return False
    return True


def _verify_google(tracker):
    console.print("If Google shows 403, press Q here and use personal setup with your own account.")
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
        ]
        command.append("--login")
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


def _save(changes, cloud):
    # Stage edits privately. Cancellation or a failed check leaves .env untouched.
    with TemporaryDirectory(dir=".", prefix=".env.setup-") as folder:
        staged = Path(folder) / ".env"
        staged.touch(mode=0o600)
        for key, value in changes.items():
            if value is not None:
                set_key(staged, key, value, quote_mode="auto")
        settings = Settings(_env_file=staged)
        if cloud:
            gemini.validate_key(settings)
        if ask.confirm("Check API key or local model availability now?", default=True).unsafe_ask():
            _check_models(settings, cloud)
        if not ask.confirm("Save these settings to .env?", default=False).unsafe_ask():
            return False
        if ENV.exists():
            backup = Path(".env.backup-" + uuid4().hex[:8])
            shutil.copy2(ENV, backup)
            console.print(f"Previous settings backed up to {backup}. Keep this file private.")
        staged.replace(ENV)
        return True


def _setup():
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
    for step in STEPS:
        changes[f"FEEDBACK_{step.upper()}_PROVIDER"] = (
            "gemini" if mode == "Hybrid" and step in cloud else None
        )

    console.print("[bold]2. Configure models[/]")
    if cloud:
        console.print("Google receives selected step inputs. Use fictional data for testing.")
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
        console.print("The local draft agent requires qwen3:8b.")

    from candidate_feedback.google_workspace.pairing import TEMPLATE_ID

    console.print("[bold]3. Connect Google Sheets and Gmail[/]")
    console.print(f"Copy https://docs.google.com/spreadsheets/d/{TEMPLATE_ID}/copy", soft_wrap=True)
    tracker = ask.text("Your spreadsheet URL or ID").unsafe_ask().strip()
    tracker = tracker.split("/spreadsheets/d/")[-1].split("/")[0].split("?")[0]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{10,}", tracker) or tracker == TEMPLATE_ID:
        raise ValueError("Enter your private spreadsheet copy's URL or ID.")
    console.print("Google access covers spreadsheets and reading and creating Gmail drafts.")
    console.print("Your new login and pairing key are saved separately from .env.")
    profile = uuid4().hex
    os.environ["FEEDBACK_GOOGLE_PROFILE"] = profile
    try:
        if not _connect_google(tracker):
            console.print("Setup cancelled. .env unchanged.")
            return
    finally:
        os.environ.pop("FEEDBACK_GOOGLE_PROFILE", None)
    changes["FEEDBACK_GOOGLE_PROFILE"] = profile
    changes["FEEDBACK_SPREADSHEET_ID"] = tracker
    trace = ask.confirm("4. Enable local Langfuse tracing?", default=False).unsafe_ask()
    changes["FEEDBACK_LIVE_LANGFUSE"] = str(trace).lower()
    table = Table("Step", "Provider", title="5. Review settings")
    for step in STEPS:
        table.add_row(step, "Gemini" if step in cloud else "Qwen")
    table.add_row("Tracker", "Sheets and Gmail verified")
    table.add_row("Langfuse", "Enabled" if trace else "Disabled")
    console.print(table)
    if not _save(changes, cloud):
        console.print("Cancelled. .env unchanged.")
        return
    console.print("[green]Saved .env[/]. Restart any running webhook to apply changes.")
    extra = "cloud" if mode == "Gemini" else "integrations"
    console.print(f"uv sync --locked --extra {extra}" + (" --extra observability" if trace else ""))
    if trace:
        console.print("Start local Langfuse first. See integrations/langfuse/README.md")
    console.print("Install cloudflared, then run uv run candidate-feedback start")


def setup():
    if not sys.stdin.isatty():
        raise RuntimeError("Run setup in an interactive terminal.")
    try:
        _setup()
    except (KeyboardInterrupt, EOFError):
        console.print("Cancelled. .env unchanged.")
        return 130
    return 0
