"""Connect to Google Workspace MCP servers and discover their tools."""

import asyncio
from contextlib import asynccontextmanager

from candidate_feedback.google_workspace.auth import access_token

SERVERS = {
    "Gmail": "https://gmailmcp.googleapis.com/mcp/v1self",
    "Sheets": "https://sheetsmcp.googleapis.com/mcp/v1self",
}


@asynccontextmanager
async def connect(url: str, token: str):
    if url not in SERVERS.values():
        raise ValueError("Expected a configured Google Workspace MCP server.")
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
            follow_redirects=False,
            trust_env=False,
        ) as http,
        streamable_http_client(url, http_client=http) as (reader, writer, _),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        yield session


async def list_tools(url: str, token: str) -> list[str]:
    async with connect(url, token) as session:
        names = []
        cursor = None
        while True:
            page = await session.list_tools(cursor=cursor)
            names.extend(tool.name for tool in page.tools)
            cursor = page.nextCursor
            if not cursor:
                return sorted(names)


async def discover() -> None:
    token = access_token()
    failures = []
    for service, url in SERVERS.items():
        try:
            async with asyncio.timeout(60):
                names = await list_tools(url, token)
            print(f"{service} ({len(names)} tools): {', '.join(names)}")
        except Exception as exc:
            while isinstance(exc, ExceptionGroup):
                exc = exc.exceptions[0]
            status = getattr(getattr(exc, "response", None), "status_code", None)
            failures.append(f"{service}: {status or type(exc).__name__}")
    if failures:
        raise RuntimeError("MCP discovery failed. " + ", ".join(failures))


async def verify_workspace(spreadsheet_id: str, *, pair=False) -> None:
    """Only inspect draft capabilities and the header row during setup."""
    from candidate_feedback.google_workspace.operations import _read_values, valid_headers
    from candidate_feedback.google_workspace.pairing import TEMPLATE_ID, pair_tracker

    if spreadsheet_id == TEMPLATE_ID:
        raise ValueError("Use File > Make a copy and paste the URL of your private copy.")
    token = access_token()
    try:
        async with asyncio.timeout(60):
            tools = await list_tools(SERVERS["Gmail"], token)
            async with connect(SERVERS["Sheets"], token) as sheets:
                headers = await _read_values(sheets, spreadsheet_id, "A1:H1")
                pairing = await _read_values(sheets, spreadsheet_id, "K1")
    except Exception:
        raise RuntimeError(
            "Google check failed. Check MCP APIs, account access and the Applications tab."
        ) from None
    if not {"create_draft", "get_draft"}.issubset(tools):
        raise RuntimeError("Gmail draft tools unavailable. Check Google permissions.")
    if not valid_headers(headers):
        raise ValueError("Check Applications!A1:H1 against integrations/google_sheets/README.md.")
    marker = pairing[0][0] if pairing and pairing[0] else ""
    if pair and marker == "CF1:inactive":
        print("In Sheets, choose Candidate Feedback > Activate Automation and approve access.")
        input("Keep the pairing key open, then press Enter here to continue: ")
        try:
            async with connect(SERVERS["Sheets"], access_token()) as sheets:
                pairing = await _read_values(sheets, spreadsheet_id, "K1")
                marker = pairing[0][0] if pairing and pairing[0] else "CF1:inactive"
        except Exception:
            raise RuntimeError(
                "Could not read pairing status. Check the sheet and try again."
            ) from None
    pair_tracker(spreadsheet_id, marker, interactive=pair)
    print("OK  Gmail draft tools available and Sheets tracker headers verified.")
