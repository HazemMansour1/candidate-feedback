# Candidate Feedback Agent

Mark an application **Rejected** in Google Sheets. The agent drafts a personalized response, checks it against job-related interview feedback, and saves it in **Gmail Drafts** for a recruiter to review. It has no send tool.

[Demo](#demo) · [Architecture](#architecture) · [How to run](#how-to-run) · [Tests and traces](#tests-and-traces) · [Code guide](#code-guide)

## Demo

Follow Lobna’s fictional application from Google Sheets to Gmail Drafts in **1 minute 5 seconds**. See which interview notes the agent filters out and how Langfuse traces the review and draft creation.

https://github.com/user-attachments/assets/6e2f47bf-5c30-4cc4-bc5e-5bde28f8273f

## Example feedback

![Lobna’s QA Engineer draft keeps feedback about software principles and access control and leaves out the comment about her clothing.](docs/images/feedback-example.svg)

<details>
<summary><strong>Read Lobna’s draft as text</strong> · QA Engineer</summary>

> **Update regarding your application for the QA Engineer position**
>
> Hi Lobna,
>
> Thank you for taking the time to meet with us recently. It was a pleasure to learn more about your background, and we were particularly impressed by your clear understanding of the core principles that guide how software is built and maintained.
>
> We're sorry to share that we won't be moving forward with your application for the QA Engineer position. We know how much time goes into preparing for a conversation like ours and that this may be hard news to receive.
>
> There was one detail from our discussion we thought might be helpful to share. When we talked about security, you weren't able to explain the difference between verifying who a user is and determining what that user is allowed to do within a system. This distinction is important for our team because it affects how we test the boundaries of access and security permissions in our applications.
>
> We truly appreciate the effort you put into the interview process. We wish you the very best of luck with your ongoing search and your next professional chapter.
>
> Warm regards,<br>
> The Recruiting Team

</details>

## Architecture

### From interview notes to a reviewed draft

When a recruiter marks an application **Rejected**, Apps Script sends a signed event with the application ID and the previous and new decisions. FastAPI verifies the signature. The workflow then uses Composio MCP (Model Context Protocol) to find the matching row and read **Interview Notes** from column F.

```mermaid
flowchart TD
    edit["Google Sheets · Mark application Rejected"] -->|Apps Script via Cloudflare| api["FastAPI · Verify signed event"]
    api --> extract["Google Sheets via MCP · Read row and interview notes by ID"]
    extract --> eligible
    subgraph workflow["LangGraph · Feedback workflow"]
        eligible{"Eligible?"} -->|No| skip["Skip application"]
        eligible -->|Yes| clean["Sanitize interview notes"]
        clean -->|Usable feedback| compose["Write the email draft in memory"]
        compose --> evaluate["Evaluate the draft against the feedback"]
        evaluate -->|Changes needed, edits left| revise["Revise the draft"]
        revise -->|New version| evaluate
        clean -->|No usable feedback| neutral["Use neutral template"]
        evaluate -->|Two revisions unsuccessful| neutral
        revise -->|Repeats a rejected draft| neutral
        evaluate -->|Approved| agent["Restricted draft agent"]
        neutral --> agent
    end
    workflow -.->|Optional traces| traces["Langfuse"]
    agent -->|If still eligible and no draft exists| gmail["Gmail via MCP · Create and verify draft"]
    gmail --> update["Google Sheets via MCP · Save the draft link and status"]
    update --> human["Recruiter reviews the email in Gmail"]
    classDef focus fill:#102d36,stroke:#297b72,color:#fff
    classDef result fill:#dbf5e9,stroke:#258368,color:#11483c
    class clean,compose,evaluate,revise focus
    class human result
```

| Step | What happens |
| --- | --- |
| **Check eligibility** | Continue only for a new rejection with **Not started** in column G and a blank cell in column H. |
| **Sanitize** | Extract job-related strengths and growth areas. Keep flagged remarks and embedded instructions out of the writer’s input. |
| **Write** | Generate a subject and body from the role and available feedback. Python adds the greeting and signature. |
| **Evaluate** | Check the decision, factual accuracy, tone, and safety. Return approval or specific revision instructions. |
| **Revise** | Fix the flagged issues and evaluate each new version again. A repeated draft or two unsuccessful revisions trigger the [neutral template](src/candidate_feedback/prompts/neutral.txt). The same template covers blank or unusable notes. |

[LangGraph](src/candidate_feedback/workflow/graph.py) controls the review loop. [Pydantic](src/candidate_feedback/schemas.py) validates structured outputs. Choose **Gemini** or **Qwen via Ollama** independently for each model step.

### Draft agent

The [draft agent](src/candidate_feedback/google_workspace/agent.py) receives an approved email or the neutral fallback. Solid arrows show the order of its [four tools](src/candidate_feedback/google_workspace/tools.py). Dashed arrows show calls to Gmail and Sheets through [Composio MCP](src/candidate_feedback/composio/workspace.py).

```mermaid
flowchart TD
    subgraph agent["LangGraph draft agent"]
        check["1. Recheck eligibility"] -->|Eligible| lookup["2. Check for an existing draft"]
        lookup -->|No existing draft| create["3. Create and verify the draft"]
        create -->|Verified| update["4. Save the status and draft link"]
    end
    check -.->|Read application status| sheets["Google Sheets via MCP"]
    lookup -.->|Check column H| sheets
    create -.->|Create and read back| gmail["Gmail via MCP"]
    update -.->|Write and confirm| sheets
    classDef focus fill:#102d36,stroke:#297b72,color:#fff
    classDef service fill:#dbf5e9,stroke:#258368,color:#11483c
    class check,lookup,create,update focus
    class sheets,gmail service
```

The agent checks for duplicates by **application ID** in Sheets. It reads the Gmail draft back to verify the recipients, subject, and body before saving an **Open draft** link in column H. A changed row or an existing draft stops the workflow. An uncertain write requires human review. The agent never sends email.

## How to run

This branch uses [Composio](COMPOSIO.md) to connect Gmail and Google Sheets. Use a dedicated Google account and fictional candidates with `@example.com` addresses. The agent never sends email.

### 1. Run the wizard

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/). In the project folder containing `pyproject.toml`, run

```sh
uv run candidate-feedback setup
```

1. Choose **Gemini** and enter a [Gemini API key](https://aistudio.google.com/apikey) for a cloud-only setup. [Qwen and hybrid modes](docs/configuration.md#choose-a-provider) also require Ollama.
2. Enter the Google address you want to use. Make a **private copy** of the tracker that opens, then paste the copy's URL into the terminal.
3. Sign in to Composio. Review the permissions and connect Gmail and Google Sheets with that same Google account.
4. When prompted, select **Candidate Feedback → Activate Automation** in your copy. Keep the key visible, press Enter in the terminal, then paste the key at the hidden prompt.
5. Choose whether to enable local Langfuse and include redacted content. Review the settings and choose **Yes** to save.

`uv` installs the Python packages automatically. The wizard creates a private local `.env` file. Keep it and any backups private because they can contain your Gemini key. The pairing key and Composio credentials stay in your OS credential store.

### 2. Start the app

If you enabled Langfuse, start Docker first. Run

```sh
uv run candidate-feedback start
```

Wait for **Ready** and leave the terminal open. In Sheets, select **Candidate Feedback → Check Connection**. Cloudflare DNS can take several minutes on startup.

### 3. Try one rejection

On **Applications**, choose a row with **Not started** in column G and a blank column H. Change just its **Decision** dropdown to **Rejected**. When the status changes to **Draft created**, click **Open draft** to review the email in Gmail. If tracing is enabled, the terminal prints the trace link.

Press Ctrl+C to stop. Next time, use only the start command. Offline edits do not replay. If a run stops midway, check both Gmail and Sheets before retrying.

<details>
<summary>Use Google's own MCP servers instead</summary>

Follow the [Google credentials guide](docs/google-credentials.md) and run `uv run candidate-feedback setup --google`. This path asks for your own Desktop OAuth JSON. The same start command loads your saved connection. The optional `start --poll` mode is available only for direct Google connections.

</details>

## Tests and traces

<details>
<summary>Run the automated checks</summary>

Run these in the project folder after setup. The tests use fictional data and leave Google Sheets and Gmail untouched.

```sh
uv run --no-sync candidate-feedback batch
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

The batch checks [200 fictional applications](examples/candidates_200.json). Expect **170 triggers, 30 skips, and zero unexpected routes**. Some tests skip when optional dependencies are absent.

</details>

[Set up local Langfuse](integrations/langfuse/README.md) to inspect revisions, fallbacks, and individual tool calls under `draft_agent`. [Explore the evaluation cases](docs/prompt-study.md).

## Code guide

- [Setup](src/candidate_feedback/setup.py) → [Composio startup](src/candidate_feedback/composio/trial.py) → [Webhook](src/candidate_feedback/webhook.py)
- [Workflow](src/candidate_feedback/workflow/graph.py) → [Nodes](src/candidate_feedback/workflow/nodes.py) → [Prompts](src/candidate_feedback/prompts/)
- [Draft agent](src/candidate_feedback/google_workspace/agent.py) → [Tools](src/candidate_feedback/google_workspace/tools.py) → [Google operations](src/candidate_feedback/google_workspace/operations.py)

[MIT License](LICENSE)
