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

Install [Git](https://git-scm.com/downloads), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/). The default setup uses **Composio** for Gmail and Google Sheets. You can skip Google Cloud project setup and OAuth downloads.

### 1. Clone and configure

```sh
git clone https://github.com/HazemMansour1/candidate-feedback.git
cd candidate-feedback
uv run candidate-feedback setup
```

1. Choose **Gemini** with a [Gemini API key](https://aistudio.google.com/apikey) or [Qwen or Hybrid](docs/configuration.md#choose-a-provider) with Ollama. Keep personal and confidential data out of [unpaid Gemini services](https://ai.google.dev/gemini-api/terms#unpaid-services).
2. Enter your Google email. Make a **private copy** of the tracker that opens and paste your copy’s URL into the terminal.
3. Sign in to Composio. Connect **only Gmail and Google Sheets** using the same Google account. Allow access to read and create Gmail drafts and to view and edit Sheets. Leave unrelated permissions unchecked. Review any broader permissions Google groups together.

### 2. Activate automation

In your copy, choose **Candidate Feedback → Activate Automation**. Reload the sheet if the menu is missing.

> **Google hasn’t verified this app?** Google may show this warning for the Apps Script in your copy. Check **Extensions → Apps Script** against [Code.gs](integrations/google_sheets/Code.gs). It watches this spreadsheet for edits and sends the application ID and decisions to your webhook. It has no Gmail access.
>
> If the code matches and you trust the copy, choose **Advanced → Go to [project name] (unsafe)**. Review the spreadsheet, trigger and external connection permissions, then choose **Allow** if you agree. [Google’s explanation](https://developers.google.com/apps-script/api/troubleshoot-authentication-authorization)

Keep the pairing key visible, press Enter in the terminal and paste the key at the hidden prompt. Choose whether to enable [local Langfuse](integrations/langfuse/README.md) and detailed traces. Confirm to save your settings in `.env`. The pairing key and Composio credentials go in your OS credential store.

### 3. Start the app

If you enabled Langfuse, start Docker first.

```sh
uv run candidate-feedback start
```

Wait for **Ready**, keep the terminal open and select **Candidate Feedback → Check Connection** in Sheets. The Cloudflare tunnel can take a few minutes to connect.

### 4. Review a draft

In **Applications**, find a row with **Not started** in column G and an empty column H. Change its **Decision** dropdown to **Rejected**. When the status becomes **Draft created**, click **Open draft** to review it in Gmail. The agent never sends email.

Press Ctrl+C to stop. Next time, just run the start command. Edits made while offline are not replayed. [Composio troubleshooting](COMPOSIO.md)

<details>
<summary>Already using direct Google OAuth?</summary>

Your existing configuration still works. To switch to Composio, run `uv run candidate-feedback setup` and choose **Start fresh**. Saving backs up your previous `.env`. For a new direct Google connection, follow the [Google credentials guide](docs/google-credentials.md) and run `uv run candidate-feedback setup --google`.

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

- [Setup](src/candidate_feedback/setup.py) → [Composio startup](src/candidate_feedback/composio/automation.py) → [Webhook](src/candidate_feedback/webhook.py)
- [Workflow](src/candidate_feedback/workflow/graph.py) → [Nodes](src/candidate_feedback/workflow/nodes.py) → [Prompts](src/candidate_feedback/prompts/)
- [Draft agent](src/candidate_feedback/google_workspace/agent.py) → [Tools](src/candidate_feedback/google_workspace/tools.py) → [Google operations](src/candidate_feedback/google_workspace/operations.py)

[MIT License](LICENSE)
