"""An opt-in test tracker, independent of the regular Google credentials and webhook."""

import asyncio
import json
from pathlib import Path
from typing import get_args

from pydantic import EmailStr, TypeAdapter

from candidate_feedback.composio.bridge import APPS, authorize, connections, execute, verify
from candidate_feedback.composio.workspace import ComposioWorkspace
from candidate_feedback.google_workspace.operations import HEADERS
from candidate_feedback.google_workspace.workflow import run_google
from candidate_feedback.observability.tracing import WorkflowTrace, local_tracing
from candidate_feedback.providers.llm import ModelProvider, check_models
from candidate_feedback.schemas import Decision
from candidate_feedback.settings import Settings
from candidate_feedback.start import _tracing

CONFIG = Path("runs/composio.json")
CASES = [
    (
        "Lobna",
        "QA Engineer",
        "Good understanding of software principles. Couldn't explain "
        "the difference between authentication and authorization. Didn't dress formally.",
    ),
    (
        "Maya",
        "Data Analyst",
        "Explained SQL joins clearly and spotted missing values. "
        "Missed duplicate records in the final report.",
    ),
    ("Omar", "Backend Engineer", "Explained API design trade-offs clearly. Too quiet for us."),
    (
        "Nora",
        "Project Coordinator",
        "Missed two dependencies when discussing the project "
        "schedule and had no contingency plan for delays.",
    ),
    (
        "Jamie",
        "Product Designer",
        "Walked us through the prototype clearly. Did not explain "
        "how user feedback informed the design changes.",
    ),
]
ROWS = [
    [
        f"C{i:02}",
        name,
        f"{name.lower()}.demo@example.com",
        role,
        "Interviewing",
        notes,
        "Not started",
    ]
    for i, (name, role, notes) in enumerate(CASES, 1)
]


def decisions(rows):
    if not rows or rows[0] != HEADERS[:5]:
        raise ValueError("Check the test tracker headers")
    result = {}
    for row in rows[1:]:
        if not row or not (key := str(row[0]).strip()):
            continue
        if key in result:
            raise ValueError("Duplicate application ID in the test tracker")
        result[key] = row[4] if len(row) > 4 else ""
    return result


async def setup(client, address):
    address = str(TypeAdapter(EmailStr).validate_python(address)).lower()
    if CONFIG.exists() and json.loads(CONFIG.read_text())["address"] != address:
        raise RuntimeError("This test folder is already paired with another account.")
    active = await connections(client, address, display=True)
    missing = [app for app in APPS if app not in active]
    if missing:
        await authorize(client, missing, address)
        await asyncio.to_thread(input, "Finish both connections, then press Enter to verify. ")
    accounts = await verify(client, address) if missing else active
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        created = await execute(
            client,
            accounts,
            "GOOGLESHEETS_CREATE_GOOGLE_SHEET1",
            title="Candidate Feedback - Composio AI trial",
        )
        data = {
            "sheet": created["spreadsheetId"],
            "address": address,
            "tab": created["sheets"][0]["properties"]["title"],
        }
        with CONFIG.open("x") as f:
            json.dump(data, f)
    ws = ComposioWorkspace(client, accounts, **json.loads(CONFIG.read_text()))
    if not await ws.read(ws.sheet, "A1:H"):
        await ws.write(f"A1:H{len(ROWS) + 1}", [HEADERS, *ROWS])
    decisions(await ws.read(ws.sheet, "A1:E"))
    print(f"Tracker https://docs.google.com/spreadsheets/d/{ws.sheet}/edit")


async def watch(ws, provider, traces, *, once=False):
    previous = decisions(await ws.read(ws.sheet, "A1:E"))
    print(f"Tracker https://docs.google.com/spreadsheets/d/{ws.sheet}/edit", flush=True)
    print(
        "Ready. Change Interviewing to Rejected in column E. Checking every 15 seconds. "
        "Ctrl+C to stop.",
        flush=True,
    )
    while True:
        await asyncio.sleep(15)
        current = decisions(await ws.read(ws.sheet, "A1:E"))
        for key, decision in current.items():
            old = previous.get(key)
            if decision != "Rejected" or old == decision or old not in get_args(Decision):
                continue
            print(f"{key} changed to Rejected. Running LangGraph...", flush=True)
            observer = (
                WorkflowTrace(
                    traces, mode=provider.model, trace_content=provider.settings.live_trace_content
                )
                if traces
                else None
            )
            state = await run_google(
                ws, ws, ws.sheet, key, provider, previous_decision=old, observer=observer
            )
            if observer:
                traces.flush()
                if observer.trace_id and (url := traces.get_trace_url(trace_id=observer.trace_id)):
                    print(f"Langfuse {url}", flush=True)
            print(f"{key} {state['outcome']} - {state['reason']}", flush=True)
            if state["outcome"] not in {"completed", "skip"}:
                raise RuntimeError("Review the tracker and Gmail before retrying.")
            if once:
                return
        previous = current


async def start(client, once):
    if not CONFIG.exists():
        raise RuntimeError("Run composio setup --account YOUR_GOOGLE_EMAIL first.")
    data = json.loads(CONFIG.read_text())
    accounts = await verify(client, data["address"])
    ws = ComposioWorkspace(client, accounts, **data)
    print(f"Gmail and Sheets verified for {ws.address}. Drafts only.", flush=True)
    settings = Settings()
    check_models(settings)
    if settings.live_langfuse:
        _tracing()
    with local_tracing(settings.live_langfuse) as traces:
        await watch(ws, ModelProvider(settings), traces, once=once)


async def main(args):
    try:
        from candidate_feedback.composio.connect import session
    except ImportError:
        raise RuntimeError(
            "Run uv sync --locked --extra integrations --extra observability"
        ) from None

    async with session() as client:
        if args.action == "setup":
            await setup(client, args.account)
        else:
            await start(client, args.once)


def run(args):
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        print("Stopped.")
    except Exception as exc:
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        # OAuth and model errors can contain secrets. Never print raw request bodies.
        message = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
        print(f"Stopped. {message}. Check the test sheet and Gmail before retrying.")
        return 1
    return 0
