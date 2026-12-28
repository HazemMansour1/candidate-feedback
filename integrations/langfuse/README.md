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

## Trace Google Sheets and Gmail

Enable Langfuse in the setup wizard and run the install command it prints.
With Docker running, start the workflow and [test one rejection](../../README.md#5-test-one-rejection).
Open **Candidate Feedback** and look for the latest `candidate-feedback` trace.
Expand `draft_agent` to inspect each tool call. A result of `needs_review`
means you should check Gmail and Sheets before another attempt.

To test a single fictional case without accessing Gmail or Sheets, run
`uv run --no-sync candidate-feedback batch --models --case B041 --langfuse`.
This uses your configured models and may consume API quota.

## Compare performance

With tracing enabled, each eligible application gets scores on its root trace.
Open [Scores](http://localhost:3000/project/candidate-feedback/scores) to
inspect individual values or [Score Analytics](http://localhost:3000/project/candidate-feedback/scores/analytics)
to compare them. Select the run's time window to avoid mixing runs. Score
metadata includes the model name. Content tracing is optional.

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

For fictional Google Sheets rows ending in `@example.com`, set
`FEEDBACK_LIVE_TRACE_CONTENT=true` in your private `.env` and restart the app.
The trace pairs the original notes with the final email. Names, IDs and email
addresses are masked, but free text can still identify someone. Keep content
tracing off for real applications. Detailed traces persist in Docker volumes.

| Step | What to inspect |
| --- | --- |
| `check_application` | Previous and current decision, draft status, eligibility and reason |
| `sanitize_feedback` | Original notes, retained observations and removed remarks |
| `generate_email` | Writer's feedback lists and first draft |
| `evaluate_email` | Reviewed email, decision and requested edits |
| `revise_email` | Previous draft, instructions and revised email |
| `neutral_fallback` | Revision count, reason and replacement email |
| `draft_agent` | Eligibility check, duplicate check, draft verification and tracker update |

Expand a generation to inspect model settings, timing and reported token counts.
With content tracing enabled, you can also compare the model response with the
validated result in its parent node.

## Stop Langfuse

Stop the services when finished. This keeps the data in Docker volumes.

```powershell
uv run --no-sync python integrations/langfuse/local.py stop
```

## Local configuration

- The [official Compose guide](https://langfuse.com/self-hosting/deployment/docker-compose)
  covers sizing. The stack uses web, worker, PostgreSQL, ClickHouse, Redis and
  MinIO. It omits the AI gateway because the app calls model providers directly.
- Only the dashboard and API port is published, on `127.0.0.1:3000`.
  Signups and Langfuse telemetry are disabled. Use a trusted personal machine.
- Keep `%LOCALAPPDATA%\candidate-feedback\langfuse.env` private
  (`~/.config/candidate-feedback/langfuse.env` on Linux and macOS).
  It contains passwords, API keys and encryption material. Keep it with your
  backups. Replacing it will not rotate existing database credentials.
- Avoid sharing the output of Docker inspection or expanded Compose config
  commands. They can include secrets. Monitor free disk space as data grows.
