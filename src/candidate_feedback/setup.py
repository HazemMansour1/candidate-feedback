"""Interactive configuration for a checkout of candidate-feedback."""

import os
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import questionary as ask
from dotenv import dotenv_values, set_key, unset_key
from rich.console import Console
from rich.table import Table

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


def _save(changes, cloud):
    # Stage edits privately. Cancellation or a failed check leaves .env untouched.
    with TemporaryDirectory(dir=".", prefix=".env.setup-") as folder:
        staged = Path(folder) / ".env"
        staged.write_bytes(ENV.read_bytes() if ENV.exists() else b"")
        previous = dotenv_values(staged)
        for key, value in changes.items():
            if value is not None:
                set_key(staged, key, value, quote_mode="auto")
            elif key in previous:
                unset_key(staged, key)
        settings = Settings(_env_file=staged)
        if any(os.getenv(key) is not None for key in changes):
            raise ValueError(
                "Unset conflicting shell variables before setup: "
                + ", ".join(key for key in changes if key in os.environ)
            )
        if cloud:
            gemini.validate_key(settings)
        if ask.confirm("Check API key or local model availability now?", default=True).unsafe_ask():
            _check_models(settings, cloud)
        if not ask.confirm("Save these settings to .env?", default=False).unsafe_ask():
            return False
        staged.replace(ENV)
        return True


def _setup():
    console.print("[bold cyan]Candidate Feedback  /  Setup[/]")
    mode = ask.select(
        "1. Choose a mode",
        choices=[
            ask.Choice("Gemini  | Cloud, requires an API key", value="Gemini"),
            ask.Choice("Qwen    | Local, requires Ollama", value="Qwen"),
            ask.Choice("Hybrid  | Choose a provider for each step", value="Hybrid"),
            ask.Choice("Demo    | Offline replay, no credentials", value="Demo"),
        ],
    ).unsafe_ask()
    if mode == "Demo":
        console.print("Offline replay needs no settings. Run uv run candidate-feedback demo")
        return

    current = Settings()
    cloud = set(STEPS) if mode == "Gemini" else set()
    if mode == "Hybrid":
        selected = {s for s in STEPS if getattr(current, s + "_provider") == "gemini"}
        if not 0 < len(selected) < len(STEPS):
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
        if (
            not current.gemini_api_key
            or not ask.confirm("Reuse the existing Gemini key?").unsafe_ask()
        ):
            console.print("https://aistudio.google.com/apikey  •  Stored in plaintext in .env")
            key = ask.password("Gemini API key", validate=lambda k: bool(k.strip())).unsafe_ask()
            changes["GEMINI_API_KEY"] = key.strip()
    if set(STEPS[:-1]) - cloud:
        changes["FEEDBACK_OLLAMA_MODEL"] = (
            ask.text(
                "Ollama model", default=current.ollama_model, validate=lambda s: bool(s.strip())
            )
            .unsafe_ask()
            .strip()
        )
    if "agent" not in cloud:
        console.print("The local draft agent requires qwen3:8b.")

    live = ask.confirm(
        "3. Configure Google Sheets and Gmail instead of local drafts?",
        default=bool(current.spreadsheet_id),
    ).unsafe_ask()
    if live:
        tracker = ask.text("Spreadsheet ID or URL", default=current.spreadsheet_id).unsafe_ask()
        tracker = tracker.strip().split("/spreadsheets/d/")[-1].split("/")[0].split("?")[0]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{10,}", tracker):
            raise ValueError("Enter a Google Sheets URL or spreadsheet ID.")
        changes["FEEDBACK_SPREADSHEET_ID"] = tracker
    else:
        changes["FEEDBACK_SPREADSHEET_ID"] = None

    trace = ask.confirm(
        "4. Enable local Langfuse tracing?", default=current.live_langfuse
    ).unsafe_ask()
    changes["FEEDBACK_LIVE_LANGFUSE"] = str(trace).lower()
    table = Table("Step", "Provider", title="5. Review settings")
    for step in STEPS:
        table.add_row(step, "Gemini" if step in cloud else "Qwen")
    table.add_row("Tracker", "Google Sheets (requires OAuth)" if live else "Local only")
    table.add_row("Langfuse", "Enabled" if trace else "Disabled")
    console.print(table)
    if current.spreadsheet_id and not live:
        console.print("Saving will remove the existing tracker ID from .env.")
    if not _save(changes, cloud):
        console.print("Cancelled. No changes saved.")
        return
    console.print("[green]Saved .env[/]. Restart any running webhook to apply changes.")
    extra = "cloud" if mode == "Gemini" else "integrations"
    console.print(f"uv sync --locked --extra {extra}" + (" --extra observability" if trace else ""))
    if trace:
        console.print("Start local Langfuse first. See integrations/langfuse/README.md")
    if live:
        console.print(
            "For Google sign-in and webhook setup see integrations/google_sheets/README.md"
        )
    console.print(
        "uv run --no-sync candidate-feedback batch --models --case B041"
        + (" --langfuse" if trace else "")
    )


def setup():
    if not sys.stdin.isatty():
        raise RuntimeError("Run setup in an interactive terminal.")
    try:
        _setup()
    except (KeyboardInterrupt, EOFError):
        console.print("Cancelled. No changes saved.")
        return 130
    return 0
