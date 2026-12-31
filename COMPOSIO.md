# Composio trial

Use this branch in its own folder. The trial runs the existing LangGraph workflow with real Google Sheets and Gmail through Composio MCP. It creates unsent drafts only. Use a dedicated account and fictional notes with `@example.com` recipients.

## Run an already paired tracker

```powershell
uv run --no-sync candidate-feedback composio start
```

1. Wait for **Ready** and open the tracker URL printed in the terminal.
2. Change **Interviewing** to **Rejected** in column E for a fresh row. Leave the terminal running.
3. The watcher checks for new decisions every 15 seconds. After generation and evaluation, look for **Draft created** and **Open draft** in columns G and H. Open the Langfuse URL printed for the run if tracing is enabled.

Use `--once` to stop after one change, or Ctrl+C to finish. The watcher ignores rows already rejected at startup and edits made while stopped. Polls use Composio tool calls. Stop the watcher when you're done.

## First run in a new folder

1. Run `uv sync --locked --extra integrations --extra observability`. Configure model settings and your own key in an ignored local `.env` using `.env.example` as a reference.
2. For local traces, start Docker and the project's local Langfuse installation. Set `FEEDBACK_LIVE_LANGFUSE=true` and `FEEDBACK_LIVE_TRACE_CONTENT=true` for this fictional data only.
3. Run `uv run --no-sync candidate-feedback composio setup --account YOUR_GOOGLE_EMAIL`. Complete Composio sign-in if requested. Review the permissions and use the same Google account for both connections. Setup reuses matching trial connections and creates a separate five-row sheet. Repeating setup in the same folder reuses the tracker.
4. Run the command above. This trial uses polling and requires no Google OAuth client JSON, Apps Script or Cloudflare tunnel.

Composio processes tracker and draft data. Cloud models receive content for their configured steps. The trial stores its local pairing in `runs/composio.json` and uses the OS credential store for Composio. If draft creation is interrupted, check Gmail and the sheet before proceeding. Local markers in `runs/composio-claims/` prevent a second creation attempt for the same sheet and application ID. Use a fresh fictional application ID for another test.
