"""Run the signed Apps Script trigger against a private Composio tracker."""

import asyncio
import json
import re
import shutil
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from candidate_feedback.composio.bridge import APPS, authorize, connections, verify
from candidate_feedback.composio.workspace import ComposioWorkspace
from candidate_feedback.google_workspace.auth import credential_store
from candidate_feedback.google_workspace.operations import HEADERS, valid_headers
from candidate_feedback.google_workspace.pairing import (
    SERVICE,
    TEMPLATE_ID,
    key_account,
    pair_tracker,
)
from candidate_feedback.google_workspace.workflow import run_google
from candidate_feedback.observability.tracing import WorkflowTrace, local_tracing
from candidate_feedback.providers.llm import ModelProvider, check_models
from candidate_feedback.settings import Settings
from candidate_feedback.start import _record, _server, _tracing, _tunnel, publish_address

CONFIG = Path("runs/composio.json")
PORT = 8010


def tracker_id(value):
    tracker = re.sub(r"^https://docs\.google\.com/spreadsheets/(?:u/\d+/)?d/", "", value.strip())
    tracker = re.split(r"[/#?]", tracker, maxsplit=1)[0]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{10,}", tracker) or tracker == TEMPLATE_ID:
        raise ValueError("Enter the URL of a private tracker copy.")
    return tracker


@asynccontextmanager
async def workspace(data, *, setup=False):
    from candidate_feedback.composio.connect import session

    address = data["address"]
    async with session() as client:
        if setup:
            print(f"Choose {address} for both Google connections.", flush=True)
            accounts = await connections(client, address, display=True)
            missing = [app for app in APPS if app not in accounts]
            if missing:
                await authorize(client, missing, address)
                input("Finish Google sign-in, then press Enter to verify. ")
                accounts = await verify(client, address)
        else:
            accounts = await verify(client, address)
        yield ComposioWorkspace(client, accounts, **data)


async def check_tracker(ws, *, interactive=False):
    headers = await ws.read(ws.sheet, "A1:K1")
    if len(headers) != 1 or not valid_headers([headers[0][:8]]):
        raise ValueError("Check the Applications tab and its headers.")
    if len(headers[0]) < 11 or not headers[0][10]:
        raise ValueError("Use the hiring tracker template and activate automation.")
    marker = headers[0][10]
    if interactive and marker == "CF1:inactive":
        print("In your copy, select Candidate Feedback > Activate Automation.")
        input("Review access, keep the pairing key visible and press Enter here. ")
        rows = await ws.read(ws.sheet, "K1")
        marker = rows[0][0] if rows and rows[0] and rows[0][0] else "CF1:inactive"
    pair_tracker(ws.sheet, marker, interactive=interactive)
    if interactive and headers[0][7] != HEADERS[7]:
        await ws.write("H1", [[HEADERS[7]]])


def tracker_data(address, tracker):
    return {"sheet": tracker_id(tracker), "address": address, "tab": "Applications"}


async def pair(address, tracker):
    """Verify the selected accounts and tracker before the wizard saves .env."""
    async with workspace(tracker_data(address, tracker), setup=True) as ws:
        await check_tracker(ws, interactive=True)


async def publish(data, record, token, *, stop=False):
    async with workspace(data) as ws:
        await check_tracker(ws)

        async def write(value):
            await ws.write("J1", [[value]])

        await publish_address(ws, ws.sheet, record, token, write, stop=stop)


async def process(data, key, previous_decision, provider):
    settings = provider.settings
    async with workspace(data) as ws:
        with local_tracing(settings.live_langfuse) as traces:
            observer = (
                WorkflowTrace(
                    traces, mode=provider.model, trace_content=settings.live_trace_content
                )
                if traces
                else None
            )
            state = await run_google(
                ws,
                ws,
                ws.sheet,
                key,
                provider,
                previous_decision=previous_decision,
                observer=observer,
            )
            print(f"{key} {state['outcome']} - {state['reason']}", flush=True)
            if observer and observer.trace_id:
                url = traces.get_trace_url(trace_id=observer.trace_id)
                if url:
                    print(f"Langfuse {url}", flush=True)
            return state


def start(once):
    from candidate_feedback.webhook import create_app

    settings = Settings()
    if settings.composio_account:
        data = tracker_data(settings.composio_account, settings.spreadsheet_id)
    elif not settings.spreadsheet_id and CONFIG.exists():
        # Existing paired trials predate the unified wizard.
        data = json.loads(CONFIG.read_text())
    else:
        raise RuntimeError("Run uv run candidate-feedback setup first.")
    sheet = tracker_id(data["sheet"])
    if data["tab"] != "Applications":
        raise ValueError("Pair a formatted template copy with candidate-feedback setup first.")
    token = credential_store().get_password(SERVICE, key_account(sheet))
    if not token:
        raise RuntimeError("Pair the tracker with candidate-feedback setup first.")
    exe = shutil.which("cloudflared")
    if not exe:
        raise RuntimeError("Install cloudflared and add it to PATH.")
    check_models(settings)
    if settings.live_langfuse:
        _tracing()
    provider = ModelProvider(settings)
    done = threading.Event()

    async def handle(spreadsheet_id, key, *, previous_decision):
        if spreadsheet_id != sheet:
            raise ValueError("Unexpected tracker")
        print(f"Received signed rejection for {key}. Running LangGraph...", flush=True)
        try:
            return await process(data, key, previous_decision, provider)
        finally:
            if once:
                done.set()

    app = create_app(spreadsheet_id=sheet, handler=handle)
    record = None
    try:
        with (
            _server(app, port=PORT) as (worker, instance),
            _tunnel(exe, instance, origin=f"http://127.0.0.1:{PORT}") as (tunnel, url),
        ):
            record = _record(url, token)
            asyncio.run(publish(data, record, token))
            print(f"Tracker https://docs.google.com/spreadsheets/d/{sheet}/edit", flush=True)
            print("Ready. Change one decision to Rejected. Ctrl+C to stop.", flush=True)
            while not done.wait(0.5):
                if not worker.is_alive() or tunnel.poll() is not None:
                    raise RuntimeError("Webhook or tunnel stopped unexpectedly.")
    finally:
        if record:
            try:
                asyncio.run(publish(data, record, token, stop=True))
            except Exception:
                print("Could not mark the tracker offline. Check Applications!J1.")


def run(*, once=False):
    try:
        start(once)
    except KeyboardInterrupt:
        print("Stopped.")
    except ImportError:
        print("Check dependencies with uv sync --locked.")
        return 1
    except Exception as exc:
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        message = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
        print(f"Stopped. {message} Check the test sheet and Gmail before retrying.")
        return 1
    return 0
