# Optional local Langfuse dashboard

Start Docker Desktop in Linux container mode. From the repository root, run

```powershell
uv run --no-sync python integrations/langfuse/local.py start
uv run --no-sync python integrations/langfuse/local.py status
```

The first start downloads images and runs database migrations. Wait for
[health](http://localhost:3000/api/public/health) to report OK, then open
[Langfuse](http://localhost:3000). Sign in as `recruiter@example.com`.
To display your generated password in a private terminal, run

```powershell
uv run --no-sync python integrations/langfuse/local.py password
```

## Trace the fictional demo

Install the optional SDK once. Use a new draft directory to avoid conflicts
with previous runs. The following commands are for PowerShell.

```powershell
uv sync --extra integrations --extra observability
$env:FEEDBACK_RUNTIME_DIR = "runs/trace-$([guid]::NewGuid())"
uv run --no-sync candidate-feedback demo --langfuse
```

Open **Candidate Feedback** and look for `candidate-feedback` traces.
Allow a few seconds for ingestion. Each of the eight rows has its own timeline.
Three stop at `check_application`. Five reach `update_tracker`. Look at the
root metadata for the outcome and revision count of saved drafts.
The neutral template means there was no usable feedback. The neutral fallback
means a revision repeated a rejected draft or both revisions failed review.

Add `--ollama` for a live model run in another fresh directory. Both modes
record node timing and routing without exporting graph state, names, IDs,
notes, email text or exception messages. Use fictional data only. Without
`--langfuse`, the demo needs neither the SDK nor the dashboard.

## Compare performance

With `--langfuse`, each eligible application gets scores on its root trace.
Open [Scores](http://localhost:3000/project/candidate-feedback/scores) to
inspect individual values or [Score Analytics](http://localhost:3000/project/candidate-feedback/scores/analytics)
to compare them. Select the run's time window to avoid mixing runs. Score
metadata includes the model name or `Offline demo`. Content tracing is optional.

| Score | What to measure |
| --- | --- |
| `workflow_completed` | Share of eligible workflows that saved a draft and updated the tracker |
| `first_pass_approved` | Share of completed personalization attempts approved without revision |
| `revision_count` | Mean number of edits per completed personalization attempt |
| `revision_success` | Share of revised applications approved within two edits |
| `neutral_fallback` | Share of completed personalization attempts that used a neutral fallback |

Skipped rows have no scores. Neutral templates and failures only count toward
completion. Approval measures the evaluator's verdict, not independent review
of the email. Older traces are unchanged.

## Inspect fictional notes and drafts

For the supplied examples only, opt in to storing content in the local project.
With Ollama running and Qwen3 8B installed, run

```powershell
$env:FEEDBACK_RUNTIME_DIR = "runs/content-$([guid]::NewGuid())"
$env:FEEDBACK_OLLAMA_MODEL = "qwen3:8b"
uv run --no-sync candidate-feedback demo --ollama --langfuse --trace-content
```

Open a `candidate-feedback-demo` trace. The root pairs the original notes
with the final saved email. Skipped rows show the decision and skip reason only.

| Step | What to inspect |
| --- | --- |
| `check_application` | Previous and current decision, draft status, eligibility and reason |
| `sanitize_feedback` | Original notes, retained observations and removed remarks |
| `generate_email` | Writer's feedback lists and first draft |
| `evaluate_email` | Reviewed email, decision and requested edits |
| `revise_email` | Previous draft, instructions and revised email |
| `neutral_fallback` | Revision count, reason and replacement email |
| `save_draft` | Final email and save confirmation |
| `update_tracker` | Previous status, save confirmation and new tracker status |

Expand a node to see each actual Ollama request as an `ollama.chat` generation.
Standard traces show model settings, elapsed time and reported token counts.
Detailed traces also show redacted system and user messages and the response
before Python validates it. The parent node shows the processed result.
Offline replay, template-only steps and local checks make no model requests.
Run the demo again to see new fields. Existing traces stay unchanged.

Detailed traces persist in Docker volumes. The demo checks the source,
tracker and example email domain, and masks the candidate's first name,
application ID and email addresses. These checks cannot anonymize arbitrary
free text. Never put real candidate data in the example files.

## Live Google workflow

The wizard enables timing and scores when you choose local tracing.
An uncertain delivery (`needs_review`) records `workflow_completed = 0`.
Expand `draft_agent` to inspect the individual tool calls. For fictional
rows ending in `@example.com` only, you can opt into notes and email content
by setting `FEEDBACK_LIVE_TRACE_CONTENT=true` and restarting. Free text may
contain personal details even after masking. Keep this disabled for real data.

## Stop Langfuse

Stop the services when finished. This keeps the data in Docker volumes.

```powershell
uv run --no-sync python integrations/langfuse/local.py stop
```

## Local configuration

- The [official Compose guide](https://langfuse.com/self-hosting/deployment/docker-compose)
  covers sizing. This demo uses web, worker, PostgreSQL, ClickHouse, Redis and
  MinIO. It omits the AI gateway because the app calls Ollama directly.
- Only the dashboard and API port is published, on `127.0.0.1:3000`.
  Signups and Langfuse telemetry are disabled. Use a trusted personal machine.
- Keep `%LOCALAPPDATA%\candidate-feedback\langfuse.env` private
  (`~/.config/candidate-feedback/langfuse.env` on Linux and macOS).
  It contains passwords, API keys and encryption material. Keep it with your
  backups. Replacing it will not rotate existing database credentials.
- Avoid sharing the output of Docker inspection or expanded Compose config
  commands. They can include secrets. Monitor free disk space as data grows.
