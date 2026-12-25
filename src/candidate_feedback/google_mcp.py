"""Discover Google Workspace tools without invoking any of them."""

import asyncio

from candidate_feedback.google_auth import access_token

SERVERS = {
    "Gmail": "https://gmailmcp.googleapis.com/mcp/v1self",
    "Sheets": "https://sheetsmcp.googleapis.com/mcp/v1self",
}


async def list_tools(url: str, token: str) -> list[str]:
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, timeout=30, follow_redirects=False
        ) as http,
        streamable_http_client(url, http_client=http) as (reader, writer, _),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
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
