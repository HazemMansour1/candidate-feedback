# Composio trial

The Composio branch uses the same formatted hiring tracker and Apps Script trigger as the regular Google workflow. The agent creates unsent Gmail drafts only. Use a dedicated test account and fictional notes with `@example.com` recipients.

## Run a paired tracker

```powershell
uv run --no-sync candidate-feedback composio start
```

1. Wait for **Ready**. Open the tracker URL printed by the command.
2. On **Applications**, change one fresh candidate’s decision from **Interviewing** to **Rejected** using the dropdown in column E. Look for **Feedback request queued**.
3. Once the workflow finishes, use **Open draft** in column H to review the unsent email. If tracing is enabled, the terminal also prints a Langfuse link.

Press Ctrl+C to stop or pass `--once` for a single test. Make edits while the app is ready. Edits made offline, bulk pastes and API changes are outside this trigger.

## One-time setup

1. Install cloudflared and run `uv sync --locked --extra integrations --extra observability`. Configure the model and key in a local `.env` using `.env.example` as a reference. For fictional content traces, start local Langfuse and set `FEEDBACK_LIVE_LANGFUSE=true` and `FEEDBACK_LIVE_TRACE_CONTENT=true`.
2. [Copy the hiring tracker template](https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy) using the account you want to connect. Keep the copy private. Select **Candidate Feedback → Activate Automation**. Review Google's permissions and keep the one-time pairing dialog open.
3. Run `uv run --no-sync candidate-feedback composio setup --account YOUR_GOOGLE_EMAIL`. Enter the copy’s URL, complete any Composio sign-in prompts for that same Google account and paste the key into the hidden terminal prompt.
4. Run the start command above. If migrating from the old plain tracker, use the new copy for edits. Setup preserves the rows in the copy and leaves your old file alone.

## How it works

Apps Script sends a signed event with the application ID and decisions through Cloudflare to FastAPI on port 8010. LangGraph reads the row through Composio, sanitizes the notes, generates and evaluates the email and runs the four restricted draft tools. The worker verifies the saved draft and its tracker link.

Startup publishes the signed tunnel address to J1. Shutdown marks it offline. Keep J1 and K1 reserved. There are no periodic Composio reads while waiting for edits. Startup, shutdown and actual workflows use tool calls. Composio may reopen the browser to renew authorization.

Composio processes tracker and draft data. Cloud models receive content for their configured steps. The OS credential store holds the pairing key and Composio credentials. The ignored file `runs/composio.json` selects the tracker. If a write is interrupted, check Gmail and Sheets before retrying. Local markers in `runs/composio-claims/` prevent duplicate creation attempts for an application ID in that tracker.
