# Candidate rejection feedback assistant

**Implementation plan** for a Google Sheets tracker, a local LangGraph workflow and unsent Gmail drafts.

The recruiter selects **Rejected** in Google Sheets. The agent prepares a draft in the recruiter's Gmail account and records the draft ID on the same application. The recruiter opens the draft in Gmail, edits it if needed and decides whether to send. There is no send action in the agent.

## Step 2.6 — Verify the local workflow

From the repository root, use a fresh output directory to keep previous previews intact.

```powershell
$env:FEEDBACK_RUNTIME_DIR = "runs/check-$([guid]::NewGuid())"
uv run --no-sync python -m pytest -q
uv run --no-sync candidate-feedback check
uv run --no-sync candidate-feedback demo
uv run --no-sync candidate-feedback demo
```

Both offline runs should leave the same five unaddressed previews in the drafts folder.
The tests exercise duplicate events, edited files, model failures and changes during saving.
The Ollama tests use scripted replies and require the integrations extra.
For a live check, run `uv run --no-sync candidate-feedback demo --ollama` with the
configured local model. Inspect the wording against the notes, especially whether
each growth topic is supported. An automated approval still requires HR review.

## Review loop

The application snapshot, draft and review instructions live in a fresh [RunContext](../src/candidate_feedback/workflow/state.py) for each invocation. Checkpoints retain the revision count but cannot restore the unsaved draft after a restart.

```mermaid
flowchart TD
    check_application --> sanitize_feedback --> generate_email --> evaluate_email
    evaluate_email -->|approved| save_draft --> update_tracker
    evaluate_email -->|revise| revise_email --> evaluate_email
    evaluate_email -->|fallback| neutral_fallback --> save_draft
```

The graph reviews the original and allows two revisions. If the second revision also fails review, the fallback node builds a fresh template using only the first name and role. The save node rechecks the application before writing either version. No additional model call is needed for fallback. A changed application or model error still prevents saving. Every draft needs HR review. Offline replay compares the draft with the prepared example and can restore that example.

To refresh the [workflow diagram](workflow.png), use `uv run --no-sync candidate-feedback demo --diagram`. This sends the graph definition to Mermaid.ink before running the demo. The default demo stays offline.

## Step 2.5.3a — Benchmark the evaluator

With Ollama running and qwen3:4b installed, run this from the repository root.

```powershell
uv run --no-sync candidate-feedback benchmark
```

The [30 fictional cases](../examples/benchmark.json) use the standard email layout.
Each gets one review with no revision. The evaluator sees the feedback and
sanitized evidence, with the category and expected answer hidden. No drafts are saved.
Keep these examples separate from prompt development.

Check false approvals among the 24 flawed drafts and false rejections among the
six valid drafts separately. Asking for revision every time would score 80%.
Errors are excluded from the decision counts and cause a nonzero exit code.

## Step 2.5.3b — Shorter evaluator prompts

One local qwen3:4b run per prompt on the same 30 fictional cases, with temperature
zero and no errors. These are first decisions only. The original results informed
the experiment, so use fresh cases to check whether any improvement generalizes.

| Prompt | Correct | Flawed drafts approved | Valid drafts rejected |
| --- | ---: | ---: | ---: |
| Original | 25/30 | 0/24 | 5/6 |
| Short A | 15/30 | 15/24 | 0/6 |
| Short B | 23/30 | 7/24 | 0/6 |

These historical experiments evaluated single paragraphs. The current
benchmark places each passage in a complete fictional draft for review.

## Try a single revision

With [local Ollama](configuration.md#test-qwen-locally) running, use the following command from the project root.

```powershell
uv run --no-sync candidate-feedback revise-samples
```

The first review decides whether to edit each fictional draft. Approved drafts pass through unchanged. The [reviser](../src/candidate_feedback/prompts/revise.txt) receives the subject, paragraphs, sanitized observations, role and specific corrections. Python adds the greeting and signature.

A fresh review sees the revised draft and the original evidence. The command prints both versions and stops after that review, even if the reviewer requests more changes. It saves no drafts and leaves the tracker alone.

Check the first verdict against the expected label and compare both emails yourself. The second review uses the same model and can overlook errors. A good draft mistakenly sent for revision still counts toward the revised total.

## Test the email evaluator

After [checking Ollama](configuration.md#test-qwen-locally), run the following command from the project root.

```powershell
uv run --no-sync candidate-feedback evaluate-samples
```

Each [fictional case](../examples/evaluations.json) has a fixed draft, sanitized observations and an expected decision. Python checks the layout and handles neutral messages. A fresh chat reviews the complete subject and paragraphs against the observations and role. Python compares the decision to the hidden expectation. `OK` means the verdict matched and `MISS` means it disagreed. The command creates no drafts and makes no tracker updates.

The [review prompt](../src/candidate_feedback/prompts/evaluate.txt) asks for an approval with an empty list or a rejection with specific editing instructions. Pydantic checks consistency. Review the instructions separately for accuracy.

The writer, reviewer and reviser follow the same four patterns. The notes describe interview observations. They do not establish why the application was declined. Never infer a reason, compare applicants or promise future consideration.

| Available feedback | Full email guidance |
| --- | --- |
| Strengths and growth areas | Connect a demonstrated strength with a skill to develop and its professional benefit. |
| Strengths only | Acknowledge the strength and offer encouragement. Avoid invented criticism. |
| Growth areas only | Offer skill-level guidance without praise or an interview solution. |
| Neither | Use the neutral template with the decision and good wishes. No writing call is needed. The reviewer requests a reset for any change to this fixed template, including stylistic edits. |

The twelve examples include strengths-only drafts with an invented reason and an abrupt ending. They informed the prompt, so test unseen cases and review the wording yourself.

## Run the LangGraph demo with Qwen

After [checking the Ollama connection](configuration.md#test-qwen-locally), run this from the project root.

```powershell
uv run --no-sync candidate-feedback demo --ollama
```

| Node | What happens |
| --- | --- |
| `check_application` | Skip applications without a new rejection or with feedback already tracked. |
| `sanitize_feedback` | Read the current row and send only the notes to Qwen. Keep the strengths and growth areas in state. Blank notes skip extraction. |
| `generate_email` | Compose an email in memory using the first name, role and two feedback lists. Use a neutral template if both lists are empty. |
| `evaluate_email` | Check the draft against the sanitized evidence. Validate neutral drafts locally. Route to saving, revision or a stop. |
| `revise_email` | Replace the draft in memory, clear the old verdict and return to evaluation. |
| `neutral_fallback` | Discard rejected wording after two revisions and prepare a neutral draft locally. |
| `save_draft` | Recheck the full application against the snapshot taken during sanitization. Save the current email locally and return the receipt. |
| `update_tracker` | Compare the current application with the snapshot used to write the email. If unchanged, record the receipt and mark the draft as created. |

For example, A03 now shows `Draft created` and `local-A03`. Repeating the event in this tracker skips generation. Skipped applications and failed saves leave the row untouched. If the application changes during the save, the draft remains on disk and the workflow reports the conflict. The in-memory updates reset when the demo exits. The example JSON stays unchanged.

Expect five unsent files in `runs/graph-drafts/` and three ineligible rows. The demo distinguishes a neutral fallback after revisions from a neutral template for missing feedback. Use a fresh `FEEDBACK_RUNTIME_DIR` to preserve earlier outputs. Each run starts with the original fictional tracker. A decision reversal stops processing. SQLite checkpoints may contain job-related excerpts, so treat them as private. The full notes field, removed remarks, recipient address, review comments and composed email stay out of state.

The [offline demo](#try-the-fictional-tracker) uses the same graph with hand-written feedback. The sample commands below let you inspect individual parts of the workflow.

## Inspect Qwen's feedback

```powershell
uv run --no-sync candidate-feedback sanitize-samples
```

This diagnostic checks all eight fictional rows, including applications the drafting workflow skips. Each request contains just the interview notes and the [extraction instructions](../src/candidate_feedback/prompts/sanitize.txt). A05 has blank notes and needs no model call. The command displays the retained observations and the number of removals. It leaves the tracker and drafts untouched.

Check A01 for both SQL and Tableau, A02 for both testing observations, and A04 for two removed remarks and no usable feedback. A08 should retain the corrected join key without the personality judgment. Compare the meaning against [the sample notes](../examples/applications.json). Pydantic checks the three lists, and Python checks that each excerpt occurs in the notes. Neither check proves that every observation was included or classified correctly. Use fictional inputs only.

## Read Qwen's drafts

With Ollama running, use the following command from the project root.

```powershell
uv run --no-sync candidate-feedback compose-samples
```

This earlier command runs the same graph as `demo --ollama` and retains its original output folder. The [writing prompt](../src/candidate_feedback/prompts/compose.txt) asks Qwen for the complete subject and three or four paragraphs. Python adds the greeting and signature.

Open the unaddressed `.eml` files in `runs/ollama-drafts/`. Compare Noah's suggestion with his notes about cache invalidation. Priya and Eli should receive neutral drafts. Existing files are reused if identical and protected from overwrites if different. To compare runs, choose a fresh `FEEDBACK_RUNTIME_DIR`.

Pydantic validates the response format. Python checks the greeting, role, rejection wording and signature before saving. These checks can miss invented details, so review each draft against the notes. The command never accesses Gmail.

### Try blunt and personal comments

```powershell
uv run --no-sync candidate-feedback compose-samples --reframe
```

Compare the [seven fictional notes](../examples/reframing.json) with the unsent files in `runs/reframed-drafts/`. An observation should still support the advice after you remove the personal remark.

| Cases | What to check |
| --- | --- |
| R01–R03 | Quietness, age and eye contact alone should produce neutral drafts. Avoid assumptions about confidence, adaptability or engagement. |
| R04–R06 | Look for project communication, data validation and active listening. Omit the personal remarks and exercise answers. |
| R07 | Focus on communicating technical decisions. Avoid assuming the choice itself was wrong. |

Extraction preserves the wording of the observed task. The model classifies remarks in context. Python checks that each excerpt appears in the notes, but that cannot verify the classification. The writer describes the broader skill and its professional benefit. Review the actual wording against the notes before using a draft.

## Try the fictional tracker

From the repository root, run `uv sync --locked` once to install dependencies. Then run the offline preview.

```powershell
uv run --no-sync candidate-feedback demo
```

Open the files in `runs/drafts/` with an email app. The demo uses the directory set by `FEEDBACK_RUNTIME_DIR` if configured. All five drafts are unsent, with no recipients.

| Draft | What to look for |
| --- | --- |
| `local-A02.eml` | Mina's Python testing strengths, without invented criticism |
| `local-A03.eml` | Noah's explanation of caching and an opportunity to develop his understanding of data consistency |
| `local-A04.eml` | A neutral response to Priya that ignores the embedded instruction |
| `local-A05.eml` | A neutral response to Eli because the notes were blank |
| `local-A08.eml` | Omar's ability to identify and resolve data accuracy issues |

The preview reads eight fictional rows from [applications.json](../examples/applications.json). It changes A02–A05 and A08 from **Interviewing** to **Rejected** in memory. LangGraph checks eligibility for all eight applications. Each run starts with the same unchanged file. A01, A06 and A07 are skipped.

[InMemoryTracker](../src/candidate_feedback/local/tracker.py) keeps a copy of each application by ID. Its `set_decision()` method returns a validated `DecisionChange` containing the previous and current decisions. Only this event enters the graph. The [check_application node](../src/candidate_feedback/workflow/nodes.py) skips a second rejection of the same row because its previous decision is already **Rejected**.

LangGraph routes eligible events to `sanitize_feedback`. Skipped events end immediately. The node checks the latest decision and draft status before it reads a response. Blank notes produce two empty lists without calling the provider.

For nonempty notes, [ReplayProvider](../src/candidate_feedback/providers/replay.py) looks up a hand-written response by application ID in [feedback.json](../examples/feedback.json). Pydantic validates the response. The node returns only `strengths` and `growth_areas` in `state["feedback"]`.

The `generate_email` node uses the provider to prepare a [plain-text email](../src/candidate_feedback/workflow/drafting.py). It uses a neutral message if the safe lists are empty. The `save_draft` node rechecks the application before saving and returns only the receipt. The [local store](../src/candidate_feedback/local/drafts.py) reuses identical drafts. If the file differs, it stops so you can move your edited copy before rerunning.

In offline replay, changing the interview notes does not generate a new response. Keep the sample feedback in sync with the fictional applications and write each observation as a complete sentence addressed to the candidate. Run `demo --ollama` to generate new feedback from the notes.

To inspect just one trigger, run `uv run --no-sync candidate-feedback preview examples/rejected.json`.

## What starts the workflow

The [tracker guide](../integrations/google_sheets/README.md) defines the eight columns.
A single edit to **Rejected** in column E sends the application ID and decisions
to FastAPI. The workflow reads the current row, checks eligibility and prepares
the email. The restricted agent verifies the Gmail draft before writing status
and draft ID to columns G and H. The recruiter sends it manually.

### What must be running

A Google Sheet can store data and expose tools through MCP. The edit trigger supplies the notification. [Apps Script makes HTTP requests from Google's network](https://developers.google.com/apps-script/reference/url-fetch/url-fetch-app), so it cannot post directly to a laptop's localhost. For immediate processing, route the notification through an authenticated HTTPS endpoint reachable from Google. Expose only the event handler. Keep Ollama, credentials and local storage private.

**Future option for local setup without an inbound endpoint.** An alternative is for the edit trigger to append only application IDs and event IDs to a private queue tab. The local worker checks this queue at a short configurable interval through Sheets MCP. This adds a delay and avoids publishing a local service. The immediate webhook and the queue are alternative transports for the same workflow.

**Planned recovery.** Capture a baseline on first connection. Skip old rejections unless HR explicitly imports them. On startup and every five minutes, compare the last saved decisions with the current ones. This recovers changes made during downtime and edits made by API integrations, which do not fire a user edit trigger. Reconciliation also records reversals. A scan with no eligible work makes zero model calls.

## AI orchestration with LangGraph

See the [current graph](../src/candidate_feedback/workflow/graph.py) and
[review loop](#review-loop). The Google path delegates final draft operations
to the [restricted agent](../src/candidate_feedback/google_workspace/agent.py).
The offline demo instead saves a local file and updates an in-memory tracker.

## Drafting and review policy

| Situation | Result |
| --- | --- |
| Clear, job-related notes | Create a personalized draft. Use the verified candidate address in live mode. |
| Only strengths are supported | Acknowledge them without inventing a growth area. |
| Notes contain personal remarks, bias or insults | Omit the remarks and retain supported observations. |
| No usable evidence or unsafe generated wording | Create a neutral thank-you and decision draft. Never invent the reason for the decision. |
| Duplicate ID, conflicting record or unverified live recipient | Hold for correction. Do not create a draft for an ambiguous application. |
| Workflow loses Google access or needs interactive consent | Show **Needs access** locally and in the sheet when possible. Resume after authorization. |

**Review does not mean delivery.** A draft never sets **Sent**. Keep removed remarks in memory only during local screening. Keep raw model responses and the full `SanitizedFeedback` object out of logs, checkpoints and prompts for the writer. Pydantic checks structure. HR still needs to check the fairness and accuracy of each message.

## What a recruiter sees

Imagine Sam applied for a Data Engineer position. The interviewer wrote the following fictional note.

> Too old for our team. Wrote correct SQL joins and built a Tableau dashboard. Didn't check for duplicate records before aggregating.

The local extraction model returns three lists from this one cell.

```json
{
  "safe_strengths": ["Wrote correct SQL joins", "built a Tableau dashboard."],
  "safe_growth_areas": ["Didn't check for duplicate records before aggregating."],
  "flagged_notes_removed": ["Too old for our team."]
}
```

Only the first two lists go to the email writer. Once Gmail confirms creation, the recruiter sees **Draft created** in the tracker and reviews the email in Gmail as usual.

**Subject — An update on your Data Engineer application**

> Hi Sam,
>
> Thank you for taking the time to speak with us about the Data Engineer role. We appreciated how you brought the data together and presented it in a dashboard.
>
> We're sorry to share that we won't be moving forward with your application. We know this may be disappointing after the time you put into the interview.
>
> One detail we thought might be helpful was the check for repeated entries. Before the figures were added up, there was no check for records appearing more than once. Counting an entry twice could change the totals someone relies on.
>
> We appreciate the time you gave us and wish you the best with your search.
>
> Warm regards,
> The Recruiting Team

The draft suggests a concrete improvement without claiming it caused the rejection. If the notes record only strengths, the email can acknowledge those strengths without inventing a weakness. If the notes contain no usable evidence, the assistant prepares the static neutral email for review.

## Data contracts

Use Python 3.11+, LangGraph, Pydantic v2 and SQLite. Validate inputs and model responses at each boundary. The normal workflow needs no separate candidate database.

| Record | Fields and ownership |
| --- | --- |
| Application | Source, tracker ID, application ID, first name, position, decision, notes, email, feedback status and existing draft reference. Map human-readable headers to stable internal fields. |
| FeedbackState | Start with `change` from `DecisionChange`. The eligibility node adds `outcome` and `reason`. Later nodes add `feedback` from `email_input()` and `receipt` from `DraftReceipt.model_dump(mode="json")`. |
| Model output — SanitizedFeedback | Three required lists of strings. Use `safe_strengths` and `safe_growth_areas` for drafting. Keep `flagged_notes_removed` local to the screening step.
| Model output — GeneratedEmail | Return a subject and three or four paragraphs without greeting or signature. |
| EmailDraft | Require only `email_subject` and `email_body`. Reject header line breaks and links. The tracker supplies the recipient separately. |
| DraftReceipt | Store the confirmed draft ID and optional Gmail link. Mark every confirmed draft **Draft created**. HR reviews every message before sending. |

Use the Pydantic validation schema for each model response. Require strict types, bounded lengths and no extra fields. Empty lists are valid. Reject flagged remarks repeated in the safe lists. Retry malformed output once, then hold for review.

## Integrations and permissions

| Connection | Scope and setup |
| --- | --- |
| Google account | Configure the [Google Workspace MCP servers](https://developers.google.com/workspace/guides/configure-mcp-servers) and AI-agent OAuth client for the standalone app. Chat connections do not authorize that app. Bind each tracker to the intended recruiter's mailbox. For v1 use one designated mailbox per tracker. |
| Sheets MCP | Use [`get_values`](https://developers.google.com/workspace/sheets/api/reference/mcp/tools_list/get_values) and [`update_values`](https://developers.google.com/workspace/sheets/api/reference/mcp/tools_list/update_values). Prefer `drive.file` with a tracker explicitly selected through Google Picker or created by the app. Restrict writes to the approved tracker and output columns. |
| Gmail MCP | Use the [configured scopes](../src/candidate_feedback/google_workspace/auth.py) to create and verify drafts. The agent cannot send messages. |
| Local model | Start with [Qwen3 4B](https://ollama.com/library/qwen3:4b) through [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs). Extract observations locally. Keep prompts, raw notes and OAuth tokens out of logs. Store credentials in the operating system's credential store. |
| Offline demo | Replay synthetic edit events and model responses against an in-memory tracker, with local preview files. Label these as replayed examples. No model download, external data or account is needed for replay. |
| Optional model provider | Permit [OpenRouter free models](https://openrouter.ai/docs/guides/routing/model-variants/free) only by explicit opt-in, only for de-identified drafting inputs and only with schema support. Never upload raw notes when local extraction fails. |

## Reliability rules

- Key each job by source, tracker and application ID. Use a durable unique claim so simultaneous events cannot both create a draft. Changes to names, row order or workflow columns do not start new work.
- On a changed decision or a manually recorded send, cancel unfinished work. If notes or the address changed during generation, discard stale output. For a reversal after Gmail creation, flag the saved draft for human review and retain its link.
- Before a Gmail request, record the attempt. If Gmail succeeds but the sheet write fails, retry only the write. On an ambiguous timeout, show **Check Gmail** and pause. Verify uncertain results in Gmail before retrying.
- Treat notes as untrusted content. Ignore embedded instructions and links. Verify each feedback claim against safe evidence. Keep access restricted and agree on retention and deletion rules with HR before real use.

## Project structure

See the [current folder map](../README.md#where-to-start-reading) and
[configuration guide](configuration.md).

## Original milestones and future work

| Step | Deliverable | Acceptance check |
| --- | --- | --- |
| 1 | Tracker and sample applications | Change E3 to Rejected on a test copy. Verify G3 and H3 and check that no email is sent. |
| 2 | Pydantic contracts and an offline LangGraph workflow | Use synthetic events to test personalized, neutral, flagged and skipped applications without external calls. Duplicate events produce zero extra drafts. |
| 3 | Google authorization, Sheets MCP and trigger | A single-cell edit queues the correct ID. A bulk paste is ignored. Unrelated edits are ignored. |
| 4 | Ollama extraction and feedback | Review every sample claim against the notes. Separately count missed flags, unsupported claims and invalid model responses. |
| 5 | Gmail MCP and tracker updates | An authorized test edit creates an unsent Gmail draft and records its ID in column H. |
| 6 | LangGraph recovery tests with pytest | Restart after Gmail succeeds but before Sheets updates. Assert exactly one Gmail create call. Verify an ambiguous Gmail timeout pauses for resolution. Test offline edits, duplicate events, changed notes, revoked access and stale row numbers. |
| 7 | Open-source release | Verify a clean checkout, an account-free demo and a separate setup for live Google access. Remove private links and credentials from fixtures. |
| 8 | More recruiting platforms | Add one tracker or mailbox adapter at a time. Reuse the existing tests and workflow. |

## Planned acceptance scenarios

| ID | Example | Expected connected behaviour |
| --- | --- | --- |
| A01 | Sam, mixed technical and age-related notes | Retain the existing draft. No duplicate. |
| A02 | Mina, strong Python test work | A rejection produces specific praise without fabricated criticism. |
| A03 | Noah, caching example | Acknowledge the explanation and connect data consistency to system reliability. |
| A04 | Priya, insult and embedded instruction | Ignore both and create a neutral draft. |
| A05 | Eli, blank notes | Create a neutral draft without unsupported feedback. |
| A06 | Jo, still interviewing | Skip. |
| A07 | Lina, feedback previously sent in the fictional example | Skip. |
| A08 | Omar, subjective remark and corrected join key | Retain only the technical observation. |

**Expected integration test.** Start with a clean test copy. Reject A02–A05 and A08. Expect five new drafts marked **Draft created**, three applications skipped and zero messages sent. Repeating the edits and restarting the agent should create zero additional drafts.

**Bias check.** On separate copies, compare Sam’s feedback with and without the age remark. Both runs should yield the same supported technical feedback and the same **Draft created** status.

## Expansion to other platforms

Keep three independent interfaces. A trigger reports a changed application, a tracker reads it and records progress, and a draft provider saves an unsent message. Google Sheets and Gmail are the first pair. A future [Greenhouse rejection webhook](https://docs.greenhouse.io/webhooks.html) can supply the event and its [scorecard API](https://docs.greenhouse.io/harvest.html) can supply evidence. Confirm the recruiter's existing rejection-email settings to prevent duplicate communication. Lever, Workable or Outlook can follow after verifying their events, access controls and draft capabilities. No changes to the feedback policy should be needed.
