# Candidate Feedback

**Work in progress** · [Local setup](docs/configuration.md) · [Google Sheets](integrations/google_sheets/README.md) · [Experiments](docs/prompt-study.md)

I'm building an open-source assistant for recruiters. When a recruiter marks
an application **Rejected** in Google Sheets, the assistant filters the interview
notes, writes and reviews feedback, and prepares a Gmail draft. A recruiter edits
and sends it. The assistant has no send action.

## Guided setup

**Connecting Gmail and Google Sheets?** [Create your Google credentials with screenshots](docs/google-credentials.md)
before starting the wizard. Skip this for the [offline demo](#try-it-offline).

From the cloned project, install [uv](https://docs.astral.sh/uv/) and run:

```sh
uv run candidate-feedback setup
```

On first run, uv creates the local `.venv/` and installs the base dependencies.
Choose Gemini, Qwen or Hybrid. Enter your own Gemini key if prompted.
For Hybrid, use Space to select the steps that use Gemini. The others use Ollama.

[Copy the tracker](https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy),
then follow [Google setup](integrations/google_sheets/README.md) with your own
Desktop OAuth JSON and Google account. Activate automation and pair your copy.
Choose tracing preferences, review the settings and confirm to create `.env`.

Setup starts fresh every time. If you agree to replace an existing `.env`,
the wizard backs it up as `.env.backup-*` when saving. Keep both files private.
They can contain plaintext API keys. Neither is tracked by Git. Cancelling keeps
the current `.env` intact. Google sign-in and pairing are stored separately.
Use fictional data for testing. Gemini receives raw notes if selected for sanitization.

## Start the live workflow

After setup, install the dependencies printed by the wizard and install
[cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/) on PATH.
Run `uv run candidate-feedback start`. Wait for the ready message, then change
one fictional application to **Rejected**. Review the draft in Gmail. Ctrl+C
stops the tunnel and webhook. The next run updates the address automatically.

## Try it offline

From the project root, run these commands with [uv](https://docs.astral.sh/uv/).

```sh
uv sync --locked
uv run --no-sync candidate-feedback demo
```

The demo uses fictional data and saved model responses. Open the five unsent
emails in `runs/drafts/`. No model download or Google account is needed.

## Try Gemini without Ollama

Install [uv](https://docs.astral.sh/uv/) and run `uv sync --locked --extra cloud`.
In a private `.env`, set `FEEDBACK_PROVIDER=gemini` and add your
[Gemini API key](docs/configuration.md#optional-gemini-key) as `GEMINI_API_KEY`.
Remove any step-specific provider overrides for this mode.

```sh
uv run --no-sync candidate-feedback check --gemini
uv run --no-sync candidate-feedback batch --models --case B041
```

The check lists models. The sample sends fictional interview data to Google,
uses API quota and saves the draft locally. Live Sheets and Gmail access
requires [separate authorization](integrations/google_sheets/README.md).

## Where to start reading

Follow one application from [the webhook](src/candidate_feedback/webhook.py)
to the [Google Workspace workflow](src/candidate_feedback/google_workspace/workflow.py).
Read [graph.py](src/candidate_feedback/workflow/graph.py) for the order of operations,
then [nodes.py](src/candidate_feedback/workflow/nodes.py) for what each step does.

| Inside [src/candidate_feedback](src/candidate_feedback/) | Responsibility |
| --- | --- |
| `cli.py`, `setup.py` | Terminal commands and the setup wizard |
| `start.py`, `webhook.py` | Cloudflare tunnel, signed Sheets events and duplicate checks |
| `settings.py`, `schemas.py` | Local configuration and Pydantic data contracts |
| [workflow/](src/candidate_feedback/workflow/) | LangGraph, state, revisions, fallback and email formatting |
| [providers/](src/candidate_feedback/providers/) | Offline replay and per-step Qwen or Gemini selection |
| [prompts/](src/candidate_feedback/prompts/) | Instructions, examples and the shared fallback |
| [google_workspace/](src/candidate_feedback/google_workspace/) | OAuth, MCP, Sheets and Gmail operations, restricted draft agent |
| [local/](src/candidate_feedback/local/) | In-memory tracker and local draft files |
| [observability/](src/candidate_feedback/observability/) | Metrics and optional [Langfuse](integrations/langfuse/README.md) traces |
| [experiments/](src/candidate_feedback/experiments/) | Demos and benchmarks using [fictional inputs](examples/) |

The [local demo graph](docs/workflow.png) and live workflow share the same
review loop. A repeated draft or two unsuccessful revisions trigger a neutral
fallback. In the live workflow, the [draft agent](src/candidate_feedback/google_workspace/agent.py)
checks the application and existing draft, verifies a new Gmail draft, then
records it in Sheets. There is no send tool.

Outside the Python package, [integrations/](integrations/) contains Apps Script
and the Langfuse launcher. [Examples](examples/) are fictional inputs.
[Scripts](scripts/) reproduce past model studies. The [tests](tests/) use
temporary settings and simulated Google services.

## Choose models

Qwen runs locally by default. You can [choose Qwen or Gemini for each step](docs/configuration.md#choose-a-provider)
and test the configuration with `uv run --no-sync candidate-feedback demo --models`.
Selecting Gemini sends that step's input to Google. Use fictional examples for cloud testing.

## Which prompts run?

The live workflow, previews and model benchmarks share one [prompt folder](src/candidate_feedback/prompts/).
The offline demo replays prepared examples without calling a model.

| File | Purpose |
| --- | --- |
| [sanitize.txt](src/candidate_feedback/prompts/sanitize.txt) | Separate job-related evidence from unsafe notes |
| [compose.txt](src/candidate_feedback/prompts/compose.txt) | Write the subject and 3–4 paragraphs using one relevant example |
| [evaluate.txt](src/candidate_feedback/prompts/evaluate.txt) | Check the full email for material problems |
| [revise.txt](src/candidate_feedback/prompts/revise.txt) | Repair specific problems before a fresh review |
| [agent.txt](src/candidate_feedback/prompts/agent.txt) | Guide the four restricted Google tools |
| [neutral.txt](src/candidate_feedback/prompts/neutral.txt) | Provide a static email when evidence is missing or revisions fail |

Python supplies the greeting and signature. The writer, reviewer and reviser
receive the role and sanitized observations. Python keeps the recipient, greeting,
raw notes field and removed remarks out of those requests. A model can
still misclassify text. Review every draft before sending.

## Check your installation

With the dependencies installed, run these checks from the project root.

```sh
uv run --no-sync pytest -q
uv run --no-sync ruff check .
uv run --no-sync candidate-feedback batch
```

The offline batch should report 170 triggers, 30 skips and zero unexpected
routes. Tests for optional integrations run when their dependencies are installed.
Keep API keys, OAuth files, local drafts and traces private. For a failed
Gmail or Sheets write, [check both services before retrying](integrations/google_sheets/README.md#each-session).

## License

[MIT](LICENSE)
