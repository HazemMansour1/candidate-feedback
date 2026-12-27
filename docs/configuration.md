# Local configuration

The offline demo and trigger checks work without a settings file.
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
| `FEEDBACK_OLLAMA_MODEL` | `qwen3:4b` | Ollama model for checks and the four feedback steps |
| `FEEDBACK_SPREADSHEET_ID` | Empty | Private spreadsheet selected in setup. The tracker tab must be named `Applications` |

## Environment choices

- `uv sync --locked` installs LangGraph, SQLite checkpointing, Pydantic,
  settings support, pytest and Ruff.
- `uv sync --locked --extra cloud` adds Gemini and Google Workspace support
  without installing the Ollama clients. The workflow still runs on your machine.
- `uv sync --locked --extra integrations` includes the cloud dependencies plus
  both Ollama clients for Qwen or hybrid setups. No servers are started.
- The package targets Python 3.11 and newer. The repository selects 3.12
  for reproducible development. Use `uv run --no-sync` after installation to
  keep the current environment unchanged.

## Choose a provider

Set `FEEDBACK_PROVIDER=qwen` (default, local Ollama) or `FEEDBACK_PROVIDER=gemini`
(Google AI Studio, requires `GEMINI_API_KEY`). This covers sanitization, writing,
evaluation, revision and the draft agent. Restart the webhook after changes.

A step setting always overrides the global choice. Existing configurations
keep working. For a single provider, remove or comment out all five step
settings shown in `.env.example`. For a hybrid setup with Gemini writing and
revising and Qwen handling the other three steps, use these settings:

```dotenv
FEEDBACK_PROVIDER=qwen
FEEDBACK_GENERATE_PROVIDER=gemini
FEEDBACK_REVISE_PROVIDER=gemini
```

**Privacy.** Use fictional inputs for cloud tests. Gemini receives the input
of each selected step. The sanitizer receives raw notes, so keep it local for
private interviews. Writing uses the role and sanitized evidence. Review adds
the email and revision adds the review instructions. Python adds the greeting and signature locally.
Free text in the notes can still contain identifying details. The agent sees only tool definitions and
status results. Its local model remains `qwen3:8b`. Each provider uses the
same four restricted tools. A failure stops processing without switching to
another provider. The neutral template makes no model request.

- `uv run --no-sync candidate-feedback demo` uses offline replay.
- `uv run --no-sync candidate-feedback demo --models` follows the settings.
- `uv run --no-sync candidate-feedback batch --models --case B041` tests one
  fictional application. Both commands with `--models` save files locally.
- `--ollama` on `demo` or `batch` forces all four feedback steps to stay local.
- `google-run`, the webhook, previews, sample commands and benchmarks follow
  the configured providers. The `--model` preview and review option selects
  the local model only. The temperature and thinking studies stay local.

Temperatures apply per step to both providers. `FEEDBACK_EVALUATE_THINKING`
controls the local evaluator only. An edit can trigger another evaluation,
so rechecks also consume quota when the evaluator is set to Gemini.

## Optional Gemini key

A key is needed only for Gemini requests.

1. Sign in to [Google AI Studio](https://aistudio.google.com/apikey) with your
   project account. If needed, use **Dashboard → Projects → Import projects**.
2. Choose **API Keys → Create API key**, select your project and name the key
   `candidate-feedback-eval`. Keep the default Gemini-only restriction.
   Use a project on the free tier for these experiments.
3. In the private project-root `.env`, put the key after `GEMINI_API_KEY=`.
   Keep `.env.example` blank. Git ignores `.env`, but the file is plain text
   and a sync service can copy it.
4. From the project root with the cloud or integrations extra installed, run
   `uv run --no-sync candidate-feedback check --gemini`. The command requests
   Google's model list using the key in a request header. It sends no candidate
   data and makes no model generation request.

For a synced folder, leave the key blank in the file. In PowerShell 7, use a
masked prompt to supply it only for the current session. Close that session
when finished.

```powershell
$env:GEMINI_API_KEY = Read-Host "Gemini API key" -MaskInput
uv run --no-sync candidate-feedback check --gemini
```

Never paste the key into chat, a command line or a tracked file. If exposed,
revoke it in AI Studio. Use fictional examples only for future cloud tests.
See [Google's key guide](https://ai.google.dev/gemini-api/docs/api-key)
and [unpaid service terms](https://ai.google.dev/gemini-api/terms).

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
[local workflow](workflow.png)
on the fictional tracker. Open the unsent drafts in `runs/graph-drafts/`.

To run the [fictional notes test](prompt-study.md#sample-commands),
use `uv run --no-sync candidate-feedback sanitize-samples`. It creates no drafts.
The ordinary `check` and `demo` commands still run without Ollama.

Do not commit real candidate records, model prompts containing private data,
tokens, OAuth downloads or local drafts. The example settings contain no
credentials. OAuth tokens use the operating system credential store.
