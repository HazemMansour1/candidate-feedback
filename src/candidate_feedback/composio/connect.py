"""Use a separate Composio sign-in for each wizard profile."""

import asyncio
import webbrowser
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import keyring
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from candidate_feedback.google_workspace.auth import profile

URL = "https://connect.composio.dev/mcp"
SERVICE = "candidate-feedback.composio-try"
PORT = 58147
CALLBACK = f"http://127.0.0.1:{PORT}/callback"


class Store:
    def __init__(self):
        name = profile()
        self.service = f"{SERVICE}.{name}" if name else SERVICE

    async def get_tokens(self):
        value = keyring.get_password(self.service, "token")
        return OAuthToken.model_validate_json(value) if value else None

    async def set_tokens(self, tokens):
        keyring.set_password(self.service, "token", tokens.model_dump_json(exclude_none=True))

    async def get_client_info(self):
        value = keyring.get_password(self.service, "client")
        return OAuthClientInformationFull.model_validate_json(value) if value else None

    async def set_client_info(self, client):
        keyring.set_password(self.service, "client", client.model_dump_json(exclude_none=True))


async def login_redirect(url):
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname != "connect.composio.dev":
        raise ValueError("Unexpected sign-in domain")
    if not webbrowser.open(url):
        raise RuntimeError("Browser did not launch")
    print("Composio sign-in opened. Finish in the browser or press Ctrl+C.", flush=True)


@asynccontextmanager
async def session():
    result = None

    async def redirect(url):
        nonlocal result
        result = asyncio.get_running_loop().create_future()
        await login_redirect(url)

    async def receive(reader, writer):
        try:
            request = await asyncio.wait_for(reader.readline(), 5)
            parts = request.split()
            if len(parts) != 3 or parts[0] != b"GET":
                return
            path = urlsplit(parts[1].decode("ascii"))
            if path.path != "/callback" or result is None or result.done():
                writer.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
                return
            params = parse_qs(path.query)
            result.set_result((params.get("code", [""])[0], params.get("state", [None])[0]))
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\n"
                b"Connection: close\r\n\r\nComposio responded. Return to the terminal."
            )
            await writer.drain()
        except (TimeoutError, ConnectionError, ValueError):
            # Browsers can open an idle socket before the actual OAuth redirect.
            return
        finally:
            writer.close()

    async def callback():
        return await asyncio.wait_for(result, timeout=600)

    auth = OAuthClientProvider(
        server_url=URL,
        client_metadata=OAuthClientMetadata(
            client_name="Candidate Feedback Agent",
            redirect_uris=[CALLBACK],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code"],
            response_types=["code"],
            scope="openid profile email",
        ),
        storage=Store(),
        redirect_handler=redirect,
        callback_handler=callback,
        timeout=620,
    )
    async with (
        await asyncio.start_server(receive, "127.0.0.1", PORT),
        httpx.AsyncClient(auth=auth, trust_env=False, timeout=90) as http,
        streamable_http_client(URL, http_client=http) as (read, write, _),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        yield client
