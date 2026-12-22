# Candidate feedback

An open-source Python and LangGraph project for recruiting teams. The goal is to
turn a rejection recorded in Google Sheets into an unsent Gmail draft that a
recruiter can review against the original interview evidence.

**Step 1 is ready.** You can run the first LangGraph node, validate a synthetic
decision change, and restore a SQLite checkpoint. The graph stops at eligibility.
It does not monitor a tracker, generate text, create drafts or send mail.

## Quick start

Use [uv](https://docs.astral.sh/uv/) from the directory containing
`pyproject.toml`. The development environment uses Python 3.12.
The first sync downloads the locked dependencies and creates a local `.venv`.
No activation, API keys, Google account or model download is needed.

```powershell
uv sync --locked --extra integrations
uv run --no-sync candidate-feedback check
uv run --no-sync candidate-feedback preview examples/rejected.json
uv run --no-sync candidate-feedback preview examples/already-drafted.json
```

| Command | What to look for |
| --- | --- |
| `check` | A successful LangGraph run and a checkpoint restored after reopening SQLite. The temporary database is deleted. |
| `preview examples/rejected.json` | `ELIGIBLE` for a new rejection without prior feedback. |
| `preview examples/already-drafted.json` | `SKIP` because the application already has a draft. |

For a lighter environment, run `uv sync --locked` without the optional clients.
Both commands above work with the core installation. Use synthetic data only.

## What runs today

The graph entry point validates input with Pydantic before the first checkpoint.
It disables LangSmith tracing for these local runs.
`check_application` returns an outcome and reason, then the graph ends.
Each preview is independent. A stored draft reference or an existing status
can prevent eligibility, but duplicate event handling across processes will
require a durable job record in a later step.

## Project map

| Location | Purpose |
| --- | --- |
| `src/candidate_feedback/graph.py` | Typed graph state, eligibility node and graph builder |
| `src/candidate_feedback/schemas.py` | Decision and feedback status contract |
| `src/candidate_feedback/cli.py` | Offline checks and event previews |
| `src/candidate_feedback/settings.py` | Validated local settings and defaults |
| `src/candidate_feedback/{trackers,providers,drafts}/` | Reserved packages for sources, models and draft storage |
| `examples/` | Two synthetic JSON events |
| `config/` | Local setup and configuration guide |
| `integrations/google_sheets/` | Planned edit trigger and tracker field mapping |
| `docs/` | Implementation plan and next milestones |
| `tests/` | Eligibility, input validation, CLI and checkpoint tests |

## Development

```powershell
uv run --no-sync pytest -q
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
```

See [environment settings](config/README.md), the
[Google Sheets integration notes](integrations/google_sheets/README.md) and
the [implementation plan](docs/implementation-plan.md). The next milestone
adds structured feedback evidence, safety rules and local draft previews.

## License

[MIT](LICENSE)
