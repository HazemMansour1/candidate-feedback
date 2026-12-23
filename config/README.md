# Local configuration

The local commands work without a settings file.
Run them from the project root. To override a default in PowerShell, start
with a private copy of the example if one does not already exist.

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Settings are read from the environment first, then the project-root `.env`,
then the defaults in `settings.py`. The `check` command validates configuration
without contacting the configured services.

| Variable | Default | Used for |
| --- | --- | --- |
| `FEEDBACK_RUNTIME_DIR` | `runs` | Parent directory for local demo drafts and the temporary SQLite check |
| `FEEDBACK_OLLAMA_HOST` | `http://127.0.0.1:11434` | Local Ollama endpoint on the same machine |
| `FEEDBACK_OLLAMA_MODEL` | `qwen3:4b` | Local model for the connection check, sanitization and writing |
| `FEEDBACK_SHEET_TAB` | `Applications` | Planned Google Sheets tab |

## Environment choices

- `uv sync --locked` installs LangGraph, SQLite checkpointing, Pydantic,
  settings support, pytest and Ruff.
- `uv sync --locked --extra integrations` also installs FastAPI, Uvicorn, the
  MCP Python SDK and the Ollama client. No servers are started.
- The package targets Python 3.11 and newer. The repository selects 3.12
  for reproducible development. Use `uv run --no-sync` after installation to
  keep the current environment unchanged.

## Test Qwen locally

Install [Ollama](https://ollama.com/download) and start the app, or run `ollama serve`
in a separate terminal. Run `ollama list` and, if needed, `ollama pull qwen3:4b`.
From the project root, install the optional dependencies and test the connection.

```powershell
uv sync --locked --extra integrations
uv run --no-sync candidate-feedback check --ollama
```

This sends a fixed arithmetic question to the local model and checks the
structured response with Pydantic. It reads no application data. The first
request may take longer while Ollama loads the model. If it times out,
use `ollama ps` to inspect the running models.

Run `uv run --no-sync candidate-feedback demo --ollama` to try the
[full graph](../docs/implementation-plan.md#run-the-langgraph-demo-with-qwen)
on the fictional tracker. Open the unsent drafts in `runs/graph-drafts/`.

To run the [fictional notes test](../docs/implementation-plan.md#inspect-qwens-feedback),
use `uv run --no-sync candidate-feedback sanitize-samples`. It creates no drafts.
The ordinary `check` and `demo` commands still run without Ollama.

Do not commit real candidate records, model prompts containing private data,
tokens, OAuth downloads or local drafts. The example settings contain no
credentials. Use the operating system's credential store when adding OAuth.
