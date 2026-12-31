# Composio setup

Follow the [setup wizard instructions](README.md#how-to-run) from a checkout of this branch. The two commands are

```sh
uv run candidate-feedback setup
uv run candidate-feedback start
```

Use the same Google address for your private tracker, Sheets and Gmail. If the tracker doesn't open automatically, use the link printed by the wizard. When Composio already has a matching connection it may skip that service's consent screen. If you pick the wrong Google account, retry the connection in the terminal and sign in with the address you entered.

## Testing tips

- To stop after one rejection, run `uv run candidate-feedback composio start --once`.
- Only single-cell edits in column E of **Applications** trigger the workflow. Bulk pastes, edits made while offline and API writes do not trigger it.
- Use a new private template copy for a fresh test. If reusing a copy with a lost pairing key, disable and reactivate automation only after stopping any app using that tracker.
- Replacing an existing `.env` creates a local backup. Cancelling leaves the file unchanged. Permissions already granted in the browser remain active.

## How it works

Apps Script sends a signed event with the application ID and decisions through Cloudflare to FastAPI on port 8010. LangGraph reads the row through Composio, sanitizes the notes, generates and evaluates the email and runs the four restricted draft tools. The worker verifies the saved draft and its tracker link.

Startup publishes the signed tunnel address to J1. Shutdown marks it offline. Keep J1 and K1 reserved. There are no periodic Composio reads while waiting for edits. Startup, shutdown and actual workflows use tool calls. Composio may reopen the browser to renew authorization.

Composio processes tracker and draft data. Cloud models receive content for their configured steps. The OS credential store holds the pairing key and Composio credentials. The wizard saves the chosen Google address and spreadsheet ID in `.env`. The earlier `runs/composio.json` file is supported for older trials without a tracker in `.env`. If a write is interrupted, check Gmail and Sheets before retrying. Local markers in `runs/composio-claims/` prevent duplicate creation attempts for an application ID in that tracker.
