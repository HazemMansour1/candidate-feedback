# Local configuration

The commands in the [quick start](../README.md) work without a settings file.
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
| `FEEDBACK_RUNTIME_DIR` | `runs` | Parent directory for the temporary SQLite check |
| `FEEDBACK_OLLAMA_HOST` | `http://127.0.0.1:11434` | Planned local inference endpoint |
| `FEEDBACK_OLLAMA_MODEL` | `qwen2.5:7b` | Planned model name |
| `FEEDBACK_SHEET_TAB` | `Applications` | Planned Google Sheets tab |

## Environment choices

- `uv sync --locked` installs LangGraph, SQLite checkpointing, Pydantic,
  settings support, pytest and Ruff.
- `uv sync --locked --extra integrations` also installs FastAPI, Uvicorn, the
  MCP Python SDK and the Ollama client. These are dependencies for upcoming
  stages. No servers are started.
- The package targets Python 3.11 and newer. The repository selects 3.12
  for reproducible development. Use `uv run --no-sync` after installation to
  keep the current environment unchanged.

Do not commit real candidate records, model prompts containing private data,
tokens, OAuth downloads or local drafts. The example settings contain no
credentials. Use the operating system's credential store when adding OAuth.
