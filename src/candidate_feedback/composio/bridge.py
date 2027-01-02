"""Select both accounts by verified address and restrict Composio MCP actions."""

import json
import secrets
import webbrowser
from urllib.parse import urlsplit

TOOLS = [
    "GOOGLESHEETS_VALUES_GET",
    "GOOGLESHEETS_VALUES_UPDATE",
    "GMAIL_CREATE_EMAIL_DRAFT",
    "GMAIL_GET_DRAFT",
]
APPS = {"gmail": "Gmail", "googlesheets": "Google Sheets"}
ALIAS = "candidate-feedback"
# Keep connections authorized before Composio became the default.
ALIASES = (ALIAS, "feedback-try")


async def call(client, name, **kwargs):
    result = await client.call_tool("COMPOSIO_" + name, kwargs)
    if result.isError:
        raise RuntimeError(name + " failed")
    payload = result.structuredContent or json.loads(result.content[0].text)
    return payload


async def connections(client, email, *, display=False):
    result = await call(
        client,
        "MANAGE_CONNECTIONS",
        toolkits=[{"name": name, "action": "list"} for name in APPS],
    )
    if not result.get("successful"):
        raise RuntimeError("Could not check Composio connections. Please retry.")
    selected = {}
    target = email.strip().lower()
    for app, label in APPS.items():
        matches = set()
        preferred = set()
        for account in result["data"]["results"][app]["accounts"]:
            address = (account.get("user_info") or {}).get("email")
            account_id = account.get("id")
            if account.get("status") != "active" or not account_id:
                continue
            if not address or address.strip().lower() != target:
                continue
            matches.add(account_id)
            alias = account.get("alias") or ""
            if any(alias == name or alias.startswith(name + "-") for name in ALIASES):
                preferred.add(account_id)

        # A wizard label breaks ties only after the Google address matches.
        choices = preferred or matches
        if len(choices) > 1:
            raise RuntimeError(
                f"Multiple active {label} connections match {email}. "
                "Review duplicate connections in Composio and retry."
            )
        if choices:
            selected[app] = next(iter(choices))
            if display:
                print(f"{label} verified for {email}")
        elif display:
            print(f"{label} needs sign-in for {email}")

    return selected


async def verify(client, email):
    selected = await connections(client, email)
    if len(selected) != len(APPS):
        raise RuntimeError(
            "Google accounts do not match. Choose the same address for Gmail and Sheets."
        )
    return selected


async def authorize(client, missing, email):
    # New aliases allow a correction without revoking an earlier account.
    alias = f"{ALIAS}-{secrets.token_hex(4)}"
    result = await call(
        client,
        "MANAGE_CONNECTIONS",
        toolkits=[{"name": app, "action": "add", "alias": alias} for app in missing],
    )
    for app in missing:
        row = ((result.get("data") or {}).get("results") or {}).get(app, {})
        url = row.get("redirect_url") or ""
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != "connect.composio.dev":
            raise RuntimeError(f"Unable to open {APPS[app]} sign-in. Check Composio connections.")
        print(f"Choose {email} in the {APPS[app]} tab.")
        if not webbrowser.open(url):
            raise RuntimeError("Browser not available")


async def execute(client, selected, slug, **kwargs):
    if slug not in TOOLS:
        raise RuntimeError("Tool outside the draft workflow allowlist")
    tool = {
        "tool_slug": slug,
        "account": selected[slug.split("_")[0].lower()],
        "arguments": kwargs,
    }
    r = await call(client, "MULTI_EXECUTE_TOOL", tools=[tool], sync_response_to_workbench=False)
    if not r.get("successful"):
        raise RuntimeError(slug + " execution failed. Check Composio activity.")
    entries = r["data"]["results"]
    if len(entries) != 1 or entries[0].get("error"):
        raise RuntimeError(slug + " returned an error. Check Composio activity.")
    output = entries[0]["response"]
    if output.get("successful") is False or output.get("error"):
        raise RuntimeError(slug + " failed. Check Composio activity.")
    return output.get("data", output)
