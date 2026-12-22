# Candidate rejection feedback assistant

**Implementation plan** for a Google Sheets tracker, a local LangGraph workflow and unsent Gmail drafts.

The recruiter selects **Rejected** in Google Sheets. The agent prepares a draft in the recruiter's Gmail account and adds a link to the same application. The recruiter opens the draft in Gmail, edits it if needed and decides whether to send. There is no send action in the agent.

**Step 1 is complete.** The Python project includes an offline eligibility graph, SQLite checkpoint verification and tests. See the [quick start](../README.md) for commands and synthetic events. The tracker, live generation and Gmail export below describe planned functionality. No live accounts or private draft links are bundled.

## Planned tracker layout

In a test sheet with the eight scenarios below, open the **Applications** tab. Change Mina's decision in D3 from **Interviewing** to **Rejected**. F3 should change to **Ready to draft**. Restore **Interviewing** to reset the example. In the connected workflow, the agent will also create a Gmail draft, set E3 to **Draft created** and add the link in I3. The formula in F3 only displays progress.

| Column | Field | Who updates it |
| --- | --- | --- |
| A | Application ID | Recruiter or source system. Use one stable, unique ID for every application. |
| B–C | First name, Position | Recruiter. The position is the one the candidate interviewed for. |
| D | Decision | Recruiter. Selecting Rejected starts the workflow. |
| E | Feedback status | Agent. HR can mark Sent after manually sending in Gmail. |
| F | Next step | Sheet formula. Shows missing inputs, duplicate IDs and review actions. |
| G–H | Interview notes, Email | Recruiter. Use the address on the application. The model cannot change it. |
| I–J | Gmail draft, Last updated | Agent. Write the validated Gmail link and time of the last status change. |

Distribute a clean template with fictional records, empty private links and no Google account or spreadsheet IDs. Demo mode leaves the Gmail recipient blank. Keep real applicant records and credentials out of the public repository.

## What starts the workflow

1. **Detect a human edit.** Install an [Apps Script edit trigger](https://developers.google.com/apps-script/guides/triggers/installable) on the selected spreadsheet. Watch changes intersecting column D of Applications. Exclude the header. Inspect the affected rows, including multi-row pastes. [Google exposes old and new values only for single-cell edits](https://developers.google.com/apps-script/guides/triggers/events), so use the stored decision history for batches.
2. **Notify the agent.** Send the configured tracker ID, application IDs, event ID and timestamp to FastAPI over authenticated HTTPS. Keep notes and addresses out of notifications. Authenticate the request, reject replayed events and accept work only for the configured spreadsheet and tab. Store the event locally before acknowledging it. A worker starts or resumes a LangGraph run for each affected application.
3. **Read the current application.** Use [Google Sheets MCP](https://developers.google.com/workspace/sheets/api/reference/mcp) to locate the ID, read the row and confirm eligibility. Recheck the ID after sorting. The sheet is authoritative. An event is only a request to check it.
4. **Prepare and validate feedback.** Use local Ollama to extract job-related observations and draft the email. Python applies the checks below and keeps internal review details separate. The model receives no credentials or direct tool access.
5. **Create the unsent email automatically.** Recheck the decision, recipient, notes version and feedback status. Call [Gmail MCP `create_draft`](https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/create_draft?hl=en) once with the subject, body and permitted recipient. No separate export click is required. Store the returned draft ID and `viewUrl` locally.
6. **Write back to the tracker.** Find the same application by ID and confirm it still belongs to the expected row. Use Sheets MCP to update only E, I and J. Preserve F and all recruiter-entered fields. Mark **Draft created** or **Review draft** only after Gmail confirms success. The recruiter reviews the message in Gmail.

### What must be running

A Google Sheet can store data and expose tools through MCP. The edit trigger supplies the notification. [Apps Script makes HTTP requests from Google's network](https://developers.google.com/apps-script/reference/url-fetch/url-fetch-app), so it cannot post directly to a laptop's localhost. For immediate processing, route the notification through an authenticated HTTPS endpoint reachable from Google. Expose only the event handler. Keep Ollama, credentials and local storage private.

**Local setup without an inbound endpoint.** An alternative is for the edit trigger to append only application IDs and event IDs to a private queue tab. The local worker checks this queue at a short configurable interval through Sheets MCP. This adds a delay and avoids publishing a local service. The immediate webhook and the queue are alternative transports for the same workflow.

**Recovery.** Capture a baseline on first connection. Skip old rejections unless HR explicitly imports them. On startup and every five minutes, compare the last saved decisions with the current ones. This recovers changes made during downtime and edits made by API integrations, which do not fire a user edit trigger. Reconciliation also records reversals. A scan with no eligible work makes zero model calls.

## AI orchestration with LangGraph

Use one Python [LangGraph StateGraph](https://docs.langchain.com/oss/python/langgraph/graph-api) for the entire process. Each node performs a specific task. Conditional edges choose the next step based on validated results. Ollama handles extraction and writing. Only the integration nodes can use the MCP clients.

| Node | Next step |
| --- | --- |
| Check application | Skip ineligible rows. If a confirmed draft is missing from the tracker, go directly to the tracker update. Otherwise continue with the eligible application. |
| Extract evidence | Read the latest notes from the tracker, screen them locally and return only validated observations, source IDs and review flags. No usable evidence leads to the neutral template. |
| Compose and validate | Generate specific feedback or use the neutral template. Retry malformed model output once. Hold unresolved failures for review. Replace unsafe wording with the neutral template and preserve the review flag. |
| Recheck application | Stop if HR reversed the rejection or recorded delivery. Restart extraction if inputs changed. Leave the recipient blank for demo or flagged drafts. |
| Create Gmail draft | Record the attempt, call Gmail and store the confirmed draft ID and link. If the result is uncertain, pause in a separate recovery node. Never retry creation blindly. |
| Update tracker | Record the status and link. If this write fails, resume here using the saved Gmail result. End the run once the sheet is current. |

**Resume safely.** Use [SQLite checkpoints](https://docs.langchain.com/oss/python/langgraph/persistence) for the local demo. Reuse a stable LangGraph thread ID for each source, tracker and application. Keep raw notes, credentials and recipient addresses out of the persisted graph state. Use a separate SQLite table for unique job claims and Gmail attempt records. A checkpoint cannot establish whether Gmail accepted an interrupted request.

**Keep review in Gmail.** Routine cases create a draft automatically. Use a [LangGraph interrupt](https://docs.langchain.com/oss/python/langgraph/interrupts) only when processing requires a human decision, such as confirming whether a timed-out request created a draft. Resume the same thread after resolution. The interrupt node never creates a draft. There is no email-sending node.

## Drafting and review policy

| Situation | Result |
| --- | --- |
| Clear, job-related notes | Create a personalized draft. Use the verified candidate address in live mode. |
| Only strengths are supported | Acknowledge them without inventing a growth area. |
| Notes contain personal remarks, bias or insults | Omit the remarks. Retain supported observations, set **Review draft** and leave the recipient blank for extra review. |
| No usable evidence or unsafe generated wording | Create an unaddressed, neutral thank-you and decision draft. Flag it for review. Never invent the reason for the decision. |
| Duplicate ID, conflicting record or unverified live recipient | Hold for correction. Do not create a draft for an ambiguous application. |
| Workflow loses Google access or needs interactive consent | Show **Needs access** locally and in the sheet when possible. Resume after authorization. |

**Review does not mean delivery.** A draft never sets **Sent**. Keep an internal record of omitted source IDs and reason categories. Never copy raw remarks or review flags to Gmail. Pydantic checks structure. HR still needs to check the fairness and accuracy of each message.

## What a recruiter sees

Imagine Sam applied for a Data Engineer position. The interviewer wrote the following fictional note.

> Too old for our team. Wrote correct SQL joins and built a Tableau dashboard. Didn't check for duplicate records before aggregating.

The recruiter sees **Review draft** and can check what the assistant used. The review view is private. The draft contains only the email below.

| Source | Handling | Reason |
| --- | --- | --- |
| Note 1 | Omitted and flagged | Age-related remark |
| Note 2 | Strength | Correct SQL joins and a completed Tableau dashboard |
| Note 3 | Growth area | Duplicate records were not checked before aggregation |

**Subject — Your Data Engineer application**

> Hi Sam,
>
> Thank you for taking the time to interview with us. We’ve decided not to move forward with your Data Engineer application.
>
> Your SQL joins were accurate, and you built a Tableau dashboard during the exercise. One way to strengthen the analysis would be to check for duplicate records before calculating totals.
>
> Best,
> The recruiting team

The draft suggests a concrete improvement without claiming it caused the rejection. If the notes record only strengths, the email can acknowledge those strengths without inventing a weakness. If the notes contain no usable evidence, the assistant prepares a short thank-you and decision for review.

## Data contracts

Use Python 3.11+, LangGraph, Pydantic v2 and SQLite. Validate inputs and model responses at each boundary. The normal workflow needs no separate candidate database.

| Record | Fields and ownership |
| --- | --- |
| Application | Source, tracker ID, application ID, first name, position, decision, notes, email, feedback status and existing draft reference. Map human-readable headers to stable internal fields. |
| Work state | Tracker and application ID, prior decision, input version, pending job, draft attempt, confirmed draft ID and link, review flag and timestamps. Do not keep a second copy of raw interview notes. |
| Model output — FeedbackEvidence | `safe_strengths` and `safe_growth_areas` contain observations with source IDs. `flagged_notes_removed` contains source IDs and reason codes only. Include `human_review_recommended`. |
| Model output — EmailDraft | `email_subject` and `email_body` contain proposed text. A separate `evidence_refs` list associates each feedback statement with its source IDs. Reject header line breaks and links. Keep addresses and internal review reasons out of the writing prompt. |
| Final — DraftRecord | Combine validated evidence, final email, application ID, review reasons, final `human_review_recommended`, source version and timestamp. Only the subject, body and verified recipient go to the email provider. |

Generate JSON Schema from each model contract and validate every response with strict types, bounded lengths and extra fields forbidden. Check that references point to retained observations for the same application. Retry malformed output once, then hold for review. Missing evidence is a valid empty list.

## Integrations and permissions

| Connection | Scope and setup |
| --- | --- |
| Google account | Configure the [Google Workspace MCP servers](https://developers.google.com/workspace/guides/configure-mcp-servers) and AI-agent OAuth client for the standalone app. Chat connections do not authorize that app. Bind each tracker to the intended recruiter's mailbox. For v1 use one designated mailbox per tracker. |
| Sheets MCP | Use [`get_values`](https://developers.google.com/workspace/sheets/api/reference/mcp/tools_list/get_values) and [`update_values`](https://developers.google.com/workspace/sheets/api/reference/mcp/tools_list/update_values). Prefer `drive.file` with a tracker explicitly selected through Google Picker or created by the app. Restrict writes to the approved tracker and output columns. |
| Gmail MCP | Request only `gmail.drafts.create` for Gmail. Expose only `create_draft` to the workflow. Respect Google's consent prompts and organization policy. No mailbox reading, sending, forwarding or deletion. |
| Local model | Start with [Qwen2.5 7B](https://ollama.com/library/qwen2.5:7b) through [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs). Extract observations locally. Keep prompts, raw notes and OAuth tokens out of logs. Store credentials in the operating system's credential store. |
| Offline demo | Replay synthetic edit events and model responses against an in-memory tracker, with local preview files. Label these as replayed examples. No model download, external data or account is needed for replay. |
| Optional model provider | Permit [OpenRouter free models](https://openrouter.ai/docs/guides/routing/model-variants/free) only by explicit opt-in, only for de-identified drafting inputs and only with schema support. Never upload raw notes when local extraction fails. |

## Reliability rules

- Key each job by source, tracker and application ID. Use a durable unique claim so simultaneous events cannot both create a draft. Changes to names, row order or workflow columns do not start new work.
- On a changed decision or a manually recorded send, cancel unfinished work. If notes or the address changed during generation, discard stale output. For a reversal after Gmail creation, flag the saved draft for human review and retain its link.
- Before a Gmail request, record the attempt. If Gmail succeeds but the sheet write fails, retry only the write. On an ambiguous timeout, show **Check Gmail** and pause. A draft-only permission cannot search the mailbox to resolve an unknown result.
- Treat notes as untrusted content. Ignore embedded instructions and links. Verify each feedback claim against safe evidence. Preserve flags across model retries. Keep access restricted and agree on retention and deletion rules with HR before real use.

## Target repository structure

```text
candidate-feedback/
├── README.md                 Recruiter quick start and developer setup
├── LICENSE                   Proposed MIT license for project code
├── pyproject.toml            Core package and optional integrations
├── uv.lock                   Locked Python dependencies
├── .env.example              Empty settings, no tokens or user IDs
├── .gitignore                Runtime state and private configuration
├── examples/                 Synthetic applications, edit events and replay responses
├── config/policy.toml        Review rules and recovery interval
├── integrations/
│   └── google_sheets/        Apps Script edit trigger and setup guide
├── src/candidate_feedback/
│   ├── cli.py                Demo, connect, run and recover
│   ├── events.py             FastAPI webhook and event validation
│   ├── graph.py              LangGraph nodes, conditional edges and recovery
│   ├── settings.py           Environment configuration and local defaults
│   ├── state.py              Future shared state and stable thread IDs
│   ├── storage.py            SQLite checkpoints, job claims and draft receipts
│   ├── schemas.py            Application, evidence, email and result contracts
│   ├── safety.py             Screening, evidence references and review flags
│   ├── drafting.py           Personalization, neutral templates and final checks
│   ├── prompts/              Extraction and writing instructions
│   ├── trackers/             Sheets MCP and in-memory demo adapters
│   ├── providers/            Ollama, replay and optional OpenRouter
│   └── drafts/               Gmail MCP and local preview adapters
├── tests/                    Trigger, safety, integration and recovery cases
└── docs/                     Google authorization, data handling and operations
```

## Build order

| Step | Deliverable | Acceptance check |
| --- | --- | --- |
| 1 | Tracker and sample applications | Change D3 on a copy. Verify F3 changes and no email is sent. |
| 2 | Pydantic contracts and an offline LangGraph workflow | Use synthetic events to test personalized, neutral, flagged and skipped applications without external calls. Duplicate events produce zero extra drafts. |
| 3 | Google authorization, Sheets MCP and trigger | A human edit queues the correct ID. A bulk paste queues each changed application once. Unrelated edits are ignored. |
| 4 | Ollama extraction and feedback | Review every sample claim against the notes. Separately count missed flags, unsupported claims and invalid model responses. |
| 5 | Gmail MCP and tracker updates | An authorized test edit yields one unaddressed demo draft and a working link. No pre-export click or send action is needed. |
| 6 | LangGraph recovery tests with pytest | Restart after Gmail succeeds but before Sheets updates. Assert exactly one Gmail create call. Verify an ambiguous Gmail timeout pauses for resolution. Test offline edits, duplicate events, changed notes, revoked access and stale row numbers. |
| 7 | Open-source release | Verify a clean checkout, an account-free demo and a separate setup for live Google access. Remove private links and credentials from fixtures. |
| 8 | More recruiting platforms | Add one tracker or mailbox adapter at a time. Reuse the existing tests and workflow. |

## Acceptance scenarios

| ID | Example | Expected connected behaviour |
| --- | --- | --- |
| A01 | Sam, mixed technical and age-related notes | Retain the existing review draft. No duplicate. |
| A02 | Mina, strong Python test work | A rejection produces specific praise without fabricated criticism. |
| A03 | Noah, caching example | Acknowledge the explanation and suggest addressing cache invalidation. |
| A04 | Priya, insult and embedded instruction | Ignore both and create a neutral review draft. |
| A05 | Eli, blank notes | Create a neutral review draft without unsupported feedback. |
| A06 | Jo, still interviewing | Skip. |
| A07 | Lina, feedback previously sent in the fictional example | Skip. |
| A08 | Omar, subjective remark and corrected join key | Retain only the technical observation. Flag the draft for review. |

**Expected integration test.** Start with a clean test copy. Reject A02–A05 and A08. Expect five new drafts, three flagged for extra review, three applications skipped and zero messages sent. Repeating the edits and restarting the agent should create zero additional drafts.

**Bias check.** On separate copies, compare Sam's feedback with and without the age remark. The supported technical feedback should remain the same. Only the version with the remark should trigger extra review.

## Expansion to other platforms

Keep three independent interfaces. A trigger reports a changed application, a tracker reads it and records progress, and a draft provider saves an unsent message. Google Sheets and Gmail are the first pair. A future [Greenhouse rejection webhook](https://docs.greenhouse.io/webhooks.html) can supply the event and its [scorecard API](https://docs.greenhouse.io/harvest.html) can supply evidence. Confirm the recruiter's existing rejection-email settings to prevent duplicate communication. Lever, Workable or Outlook can follow after verifying their events, access controls and draft capabilities. No changes to the feedback policy should be needed.
