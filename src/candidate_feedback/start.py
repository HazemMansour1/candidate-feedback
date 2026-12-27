"""Own the local webhook and Quick Tunnel for one CLI session."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from getpass import getpass
from importlib.util import find_spec
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

import httpx

from candidate_feedback.google_workspace import mcp
from candidate_feedback.google_workspace.operations import _read_values
from candidate_feedback.settings import Settings
from candidate_feedback.setup import STEPS, _check_models

ORIGIN = "http://127.0.0.1:8000"
HOST = r"https://[a-z0-9-]+\.trycloudflare\.com"
CELL = "Applications!J1"
OFFLINE = "Candidate Feedback offline"


def _check(settings):
    if not settings.spreadsheet_id:
        raise ValueError("Run candidate-feedback setup and select Google Sheets first.")
    cloud = {s for s in STEPS if getattr(settings, s + "_provider") == "gemini"}
    extra = "cloud" if len(cloud) == len(STEPS) else "integrations"
    packages = ["uvicorn", "fastapi", "google_auth_oauthlib", "keyring", "mcp"]
    if extra == "integrations":
        packages += ["ollama", "langchain_ollama"]
    if settings.live_langfuse:
        packages.append("langfuse")
    if any(find_spec(name) is None for name in packages):
        tracing = " --extra observability" if settings.live_langfuse else ""
        raise RuntimeError(f"Install dependencies with uv sync --locked --extra {extra}{tracing}")
    exe = shutil.which("cloudflared")
    if not exe:
        raise RuntimeError("Install cloudflared and add it to PATH.")
    print("Configuration loaded.", flush=True)
    _check_models(settings, cloud)
    asyncio.run(mcp.verify_workspace(settings.spreadsheet_id))
    return exe


def _tracing():
    from candidate_feedback.observability.tracing import local_tracing

    def healthy():
        try:
            return httpx.get(
                "http://127.0.0.1:3000/api/public/health", timeout=2, trust_env=False
            ).is_success
        except httpx.HTTPError:
            return False

    if not healthy():
        print("Starting local Langfuse with Docker...", flush=True)
        helper = Path("integrations/langfuse/local.py")
        if (
            not helper.is_file()
            or subprocess.run(
                [sys.executable, str(helper), "start"],
                env={**os.environ, "COMPOSE_PROGRESS": "plain"},
            ).returncode
        ):
            raise RuntimeError("Start Docker or disable Langfuse in setup.")
        for _ in range(60):
            if healthy():
                break
            time.sleep(2)
        else:
            raise RuntimeError("Langfuse did not become ready.")
    with local_tracing(True) as client:
        if not client.auth_check():
            raise RuntimeError("Check your local Langfuse credentials.")
    print("Langfuse connected. Docker stays available for trace review.", flush=True)


def _record(url, token):
    from candidate_feedback.webhook import sign

    return url + "|" + sign(token, ("tunnel:" + url).encode())


async def _publish(sheet_id, record, token, *, stop=False):
    """Never replace unrelated settings or clear a newer session on exit."""
    try:
        async with (
            asyncio.timeout(35),
            mcp.connect(mcp.SERVERS["Sheets"], mcp.access_token()) as sheets,
        ):

            async def current():
                rows = await _read_values(sheets, sheet_id, "J1")
                return rows[0][0] if rows and rows[0] else ""

            previous = await current()
            if stop and previous != record:
                return
            if previous not in ("", OFFLINE):
                url = str(previous).partition("|")[0]
                if not re.fullmatch(HOST + "/webhooks/rejection", url) or previous != _record(
                    url, token
                ):
                    raise ValueError("Applications!J1 already contains unrelated data.")
            value = OFFLINE if stop else record
            result = await sheets.call_tool(
                "update_values", {"spreadsheetId": sheet_id, "range": CELL, "values": [[value]]}
            )
            if result.isError or await current() != value:
                raise RuntimeError("Tracker did not confirm the tunnel address.")
    except Exception as exc:
        raise RuntimeError(
            "Cannot update Applications!J1. Check write access and reserved cell."
        ) from exc


@contextmanager
def _server():
    import uvicorn

    from candidate_feedback.webhook import create_app

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8000, access_log=False))
    worker = Thread(target=server.run)
    worker.start()
    try:
        for _ in range(100):
            if server.started and worker.is_alive():
                break
            if not worker.is_alive():
                raise RuntimeError("Cannot start FastAPI. Check port 8000.")
            time.sleep(0.1)
        else:
            raise RuntimeError("FastAPI startup timed out.")
        yield worker, app.state.instance
    finally:
        server.should_exit = True
        worker.join()


@contextmanager
def _tunnel(exe, instance):
    print("FastAPI ready. Checking the public route through Cloudflare...", flush=True)
    command = [exe, "tunnel", "--no-autoupdate", "--url", ORIGIN]
    hosts = Queue()

    def drain(stream):
        for line in stream:
            match = re.search(HOST + r"(?=\s|$)", line)
            if match:
                hosts.put(match.group())

    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        creationflags=flags,
    ) as process:
        try:
            Thread(target=drain, args=(process.stdout,), daemon=True).start()
            deadline = time.monotonic() + 90
            host = None
            while time.monotonic() < deadline and process.poll() is None:
                if not host:
                    try:
                        host = hosts.get(timeout=1)
                    except Empty:
                        continue
                try:
                    r = httpx.get(host + "/health", timeout=5, trust_env=False)
                    if r.is_success and r.json() == {"instance": instance}:
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(2)
            else:
                raise RuntimeError(
                    "Cloudflare failed to reach this webhook. Check cloudflared and retry."
                )
            yield process, host + "/webhooks/rejection"
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


def start():
    try:
        settings = Settings()
        exe = _check(settings)
        from candidate_feedback.google_workspace.auth import credential_store
        from candidate_feedback.google_workspace.pairing import SERVICE, key_account, saved_key

        vault = credential_store()
        token = saved_key(vault, settings.spreadsheet_id)
        if not token and sys.stdin.isatty():
            token = getpass("Enter the WEBHOOK_TOKEN from Apps Script (hidden): ")
            if re.fullmatch(r"[a-zA-Z0-9_-]{32,}", token):
                vault.set_password(SERVICE, key_account(settings.spreadsheet_id), token)
            else:
                raise ValueError("Use at least 32 random letters, digits, hyphens or underscores.")
        if not token or len(token) < 32:
            raise RuntimeError(
                "Set up WEBHOOK_TOKEN first. See integrations/google_sheets/README.md."
            )
        if settings.live_langfuse:
            _tracing()
        with _server() as (worker, instance), _tunnel(exe, instance) as (tunnel, url):
            print("Cloudflare connected. Updating the Apps Script address...", flush=True)
            record = _record(url, token)
            try:
                asyncio.run(_publish(settings.spreadsheet_id, record, token))
                print(
                    "Tunnel address published. Ready for rejection events. Ctrl+C to stop.",
                    flush=True,
                )
                while worker.is_alive() and tunnel.poll() is None:
                    time.sleep(0.25)
                raise RuntimeError("Webhook or tunnel stopped unexpectedly. Run start again.")
            finally:
                try:
                    asyncio.run(_publish(settings.spreadsheet_id, record, token, stop=True))
                except RuntimeError:
                    print(
                        "Could not mark the tunnel offline. Check Applications!J1.", file=sys.stderr
                    )
    except KeyboardInterrupt:
        print("Stopped the webhook and tunnel.")
    return 0
