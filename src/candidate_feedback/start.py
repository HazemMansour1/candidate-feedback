"""Own the local webhook and Quick Tunnel for one CLI session."""

import asyncio
import os
import re
import shutil
import socket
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
from candidate_feedback.google_workspace.pairing import sign
from candidate_feedback.providers.llm import check_models
from candidate_feedback.settings import STEPS, Settings

ORIGIN = "http://127.0.0.1:8000"
HOST = r"https://[a-z0-9-]+\.trycloudflare\.com"
TUNNEL_TIMEOUT = 15 * 60
ROUTE_INTERVAL = 10
CELL = "Applications!J1"
OFFLINE = "Candidate Feedback offline"


def _check(settings, *, poll=False):
    if not settings.spreadsheet_id:
        raise ValueError("Run candidate-feedback setup and select Google Sheets first.")
    extra = "cloud" if len(settings.cloud_steps) == len(STEPS) else "integrations"
    packages = ["uvicorn", "fastapi", "google_auth_oauthlib", "keyring", "mcp"]
    if extra == "integrations":
        packages += ["ollama", "langchain_ollama"]
    if settings.live_langfuse:
        packages.append("langfuse")
    if any(find_spec(name) is None for name in packages):
        tracing = " --extra observability" if settings.live_langfuse else ""
        raise RuntimeError(f"Install dependencies with uv sync --locked --extra {extra}{tracing}")
    exe = shutil.which("cloudflared")
    if not exe and not poll:
        raise RuntimeError("Install cloudflared and add it to PATH.")
    print("Configuration loaded.", flush=True)
    check_models(settings)
    asyncio.run(mcp.verify_workspace(settings.spreadsheet_id))
    return exe


def _tracing(*, trace_content):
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
    if trace_content:
        print(
            "Langfuse connected. Recording redacted notes and drafts for all applications.",
            flush=True,
        )
    else:
        print("Langfuse connected. Recording workflow metrics only.", flush=True)


def _record(url, token):
    return url + "|" + sign(token, ("tunnel:" + url).encode())


async def publish_address(sheets, sheet_id, record, token, write, *, stop=False):
    """Change only a blank, offline or correctly signed tunnel cell for this tracker."""

    async def current():
        rows = await _read_values(sheets, sheet_id, "J1")
        return rows[0][0] if rows and rows[0] else ""

    previous = await current()
    if stop and previous != record:
        return
    if previous not in ("", OFFLINE):
        url = str(previous).partition("|")[0]
        if not re.fullmatch(HOST + "/webhooks/rejection", url) or previous != _record(url, token):
            raise ValueError("Applications!J1 already contains unrelated data.")
    value = OFFLINE if stop else record
    await write(value)
    if await current() != value:
        raise RuntimeError("Tracker did not confirm the tunnel address.")


async def _publish(sheet_id, record, token, *, stop=False):
    """Never replace unrelated settings or clear a newer session on exit."""
    try:
        async with (
            asyncio.timeout(35),
            mcp.connect(mcp.SERVERS["Sheets"], mcp.access_token()) as sheets,
        ):

            async def write(value):
                result = await sheets.call_tool(
                    "update_values", {"spreadsheetId": sheet_id, "range": CELL, "values": [[value]]}
                )
                if result.isError:
                    raise RuntimeError("Tracker address update failed")

            await publish_address(sheets, sheet_id, record, token, write, stop=stop)
    except Exception as exc:
        raise RuntimeError(
            "Cannot update Applications!J1. Check write access and reserved cell."
        ) from exc


@contextmanager
def _server(app=None, *, port=8000):
    import uvicorn

    from candidate_feedback.webhook import create_app

    if app is None:
        app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False))
    worker = Thread(target=server.run)
    worker.start()
    try:
        for _ in range(100):
            if server.started and worker.is_alive():
                break
            if not worker.is_alive():
                raise RuntimeError(f"Cannot start FastAPI. Check port {port}.")
            time.sleep(0.1)
        else:
            raise RuntimeError("FastAPI startup timed out.")
        yield worker, app.state.instance
    finally:
        server.should_exit = True
        worker.join()


@contextmanager
def _quick_tunnel(exe, origin=ORIGIN):
    """Own one cloudflared process until shutdown, cancellation or failure."""
    command = [exe, "tunnel", "--no-autoupdate", "--url", origin]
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
            yield process, hosts
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


def _is_dns_error(exc):
    # HTTPX wraps the resolver error in a transport exception.
    while exc is not None:
        if isinstance(exc, socket.gaierror):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _wait_for_route(process, hosts, instance, *, origin=ORIGIN):
    """Keep the issued hostname while Cloudflare publishes its DNS record."""
    host = None
    deadline = time.monotonic() + 90  # Time to obtain a URL from cloudflared.
    reason = "cloudflared did not issue a Quick Tunnel URL"
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            raise RuntimeError(
                f"cloudflared exited before the tunnel was ready (code {code}). "
                "Check your network and cloudflared installation."
            )
        if not host:
            try:
                host = hosts.get(timeout=1)
            except Empty:
                continue
            started = time.monotonic()
            deadline = started + TUNNEL_TIMEOUT

        check = time.monotonic()
        try:
            response = httpx.get(
                host + "/health", timeout=min(5, deadline - check), trust_env=False
            )
            if response.is_success:
                if response.json() == {"instance": instance}:
                    return host
                reason = "the public route did not match this FastAPI instance"
            else:
                reason = f"the public health check returned HTTP {response.status_code}"
        except httpx.ConnectError as exc:
            reason = (
                "Waiting for Cloudflare DNS"
                if _is_dns_error(exc)
                else "could not connect to the public tunnel"
            )
        except httpx.TimeoutException:
            reason = "the public health request timed out"
        except httpx.HTTPError:
            reason = "the public health request failed"
        except ValueError:
            reason = "the public health check returned invalid JSON"

        minutes, seconds = divmod(int(time.monotonic() - started), 60)
        print(f"[{minutes:02d}:{seconds:02d} elapsed] {reason}. Retrying...", flush=True)
        next_check = min(check + ROUTE_INTERVAL, deadline)
        time.sleep(max(0, next_check - time.monotonic()))

    hint = (
        "For direct Sheets monitoring, run uv run --no-sync candidate-feedback start --poll."
        if origin == ORIGIN
        else "Retry uv run --no-sync candidate-feedback composio start."
    )
    raise RuntimeError(f"Cloudflare startup timed out. Last check: {reason}. {hint}")


@contextmanager
def _tunnel(exe, instance, *, origin=ORIGIN):
    print(
        "FastAPI ready. Checking one Cloudflare address every 10 seconds for up to 15 minutes.",
        flush=True,
    )
    with _quick_tunnel(exe, origin) as (process, hosts):
        host = _wait_for_route(process, hosts, instance, origin=origin)
        yield process, host + "/webhooks/rejection"


async def _decisions(sheet_id):
    """Read decisions by stable ID. Refuse to compete with a published webhook."""
    from candidate_feedback.google_workspace.operations import HEADERS

    try:
        async with (
            asyncio.timeout(35),
            mcp.connect(mcp.SERVERS["Sheets"], mcp.access_token()) as sheets,
        ):
            address = await _read_values(sheets, sheet_id, "J1")
            rows = await _read_values(sheets, sheet_id, "A1:E")
    except Exception:
        raise RuntimeError("Cannot read decisions. Check your Google connection.") from None
    if address and address[0] and address[0][0] not in ("", OFFLINE):
        raise RuntimeError("Stop the active webhook before polling. Check Applications!J1.")
    if not rows or rows[0] != HEADERS[:5]:
        raise RuntimeError("Check the Applications column headers.")
    decisions = {}
    for row in rows[1:]:
        if not row or not (key := str(row[0]).strip()):
            continue
        if key in decisions:
            raise RuntimeError("Duplicate Application ID. Check column A.")
        decisions[key] = row[4] if len(row) > 4 else ""
    return decisions


async def _poll(sheet_id):
    from typing import get_args

    from candidate_feedback.google_workspace.workflow import run_live
    from candidate_feedback.schemas import Decision

    previous = await _decisions(sheet_id)
    review = set(os.environ.get("FEEDBACK_REVIEW_IDS", "").split())
    print("Ready. Checking Sheets every 15 seconds for new rejections. Ctrl+C to stop.", flush=True)
    while True:
        await asyncio.sleep(15)
        current = await _decisions(sheet_id)
        for key, decision in current.items():
            old = previous.get(key)
            if (
                decision != "Rejected"
                or old == decision
                or old not in get_args(Decision)
                or key in review
            ):
                continue
            try:
                result = await run_live(sheet_id, key, previous_decision=old)
                if result["outcome"] in {"completed", "skip"}:
                    print("Feedback workflow:", result["outcome"], flush=True)
                    continue
            except Exception:
                # A draft may exist even if recording the link failed.
                pass
            review.add(key)
            print(f"Check Gmail and Sheets for {key!r} before retrying.", flush=True)
        previous = current


def start(*, poll=False):
    try:
        settings = Settings()
        exe = _check(settings, poll=True) if poll else _check(settings)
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
            _tracing(trace_content=settings.live_trace_content)
        if poll:
            asyncio.run(_publish(settings.spreadsheet_id, OFFLINE, token))
            asyncio.run(_poll(settings.spreadsheet_id))
            return 0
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
        print("Stopped polling." if poll else "Stopped the webhook and tunnel.")
    return 0
