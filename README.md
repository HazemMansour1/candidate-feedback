# Candidate Feedback Agent

Mark an application **Rejected** in Google Sheets. The agent drafts a personalized response, checks it against job-related interview feedback, and saves it in **Gmail Drafts** for a recruiter to review. It has no send tool.

[Architecture](#architecture) · [Try it offline](#try-it-offline) · [Connect Google](#connect-google) · [Tests and traces](#tests-and-traces) · [Code guide](#code-guide)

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

When a recruiter marks an application **Rejected**, Apps Script sends a signed event with the application ID and the previous and new decisions. FastAPI verifies the signature. The workflow then uses Google Sheets MCP (Model Context Protocol) to find the matching row and read **Interview Notes** from column F.

```mermaid
flowchart TD
    edit["Google Sheets · Mark application Rejected"] -->|Apps Script via Cloudflare| api["FastAPI · Verify signed event"]
    api --> extract["Google Sheets MCP · Read row and interview notes by ID"]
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
        revise -->|Repeated draft| neutral
        evaluate -->|Approved| agent["Restricted draft agent"]
        neutral --> agent
    end
    workflow -.->|Optional traces| traces["Langfuse"]
    agent -->|If still eligible and no draft exists| gmail["Gmail MCP · Create and verify draft"]
    gmail --> update["Google Sheets MCP · Record draft ID and status"]
    update --> human["Recruiter reviews the email in Gmail"]
    classDef focus fill:#102d36,stroke:#297b72,color:#fff
    classDef result fill:#dbf5e9,stroke:#258368,color:#11483c
    class clean,compose,evaluate,revise focus
    class human result
```

| Step | What happens |
| --- | --- |
| **Check eligibility** | Continue only for a new rejection with **Not started** in column G and no draft ID in column H. |
| **Sanitize** | Extract job-related strengths and growth areas. Keep flagged remarks and embedded instructions out of the writer’s input. |
| **Write** | Generate a subject and body from the role and available feedback. Python adds the greeting and signature. |
| **Evaluate** | Check the decision, factual accuracy, tone, and safety. Return approval or specific revision instructions. |
| **Revise** | Fix the flagged issues and evaluate each new version again. A repeated draft or two unsuccessful revisions trigger the [neutral template](src/candidate_feedback/prompts/neutral.txt). The same template covers blank or unusable notes. |

[LangGraph](src/candidate_feedback/workflow/graph.py) controls the review loop. [Pydantic](src/candidate_feedback/schemas.py) validates structured outputs. Choose **Gemini** or **Qwen via Ollama** independently for each model step. [View the offline workflow diagram](docs/workflow.png).

### Draft agent

The [draft agent](src/candidate_feedback/google_workspace/agent.py) receives an approved email or the neutral fallback. Solid arrows show the order of its [four tools](src/candidate_feedback/google_workspace/tools.py). Dashed arrows show calls to the [Google Workspace MCP servers](src/candidate_feedback/google_workspace/mcp.py).

```mermaid
flowchart TD
    subgraph agent["LangGraph draft agent"]
        check["1. Recheck eligibility"] -->|Eligible| lookup["2. Check for an existing draft"]
        lookup -->|No draft ID| create["3. Create and verify the draft"]
        create -->|Verified| update["4. Record status and draft ID"]
    end
    check -.->|Read application status| sheets["Google Sheets MCP"]
    lookup -.->|Look up draft ID| sheets
    create -.->|Create and read back| gmail["Gmail MCP"]
    update -.->|Write and confirm| sheets
    classDef focus fill:#102d36,stroke:#297b72,color:#fff
    classDef service fill:#dbf5e9,stroke:#258368,color:#11483c
    class check,lookup,create,update focus
    class sheets,gmail service
```

The agent checks for duplicates by **application ID** in Sheets. It reads the Gmail draft back to verify the recipients, subject, and body before updating the tracker. A changed row or an existing draft stops the workflow. An uncertain write requires human review. The agent never sends email.

## How to run

### Try it offline

**1. Get the project.** Install [Git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/getting-started/installation/). Open a terminal and run these commands once.

```sh
git clone https://github.com/HazemMansour1/candidate-feedback.git
cd candidate-feedback
```

**2. Run the demo.** The first run needs internet access to install dependencies. The demo itself replays saved model responses for fictional interviews. You don’t need a Google account, API key, or local model.

```sh
uv run --locked candidate-feedback demo
```

**3. Open the drafts.** Look for **5 completed** and **3 skipped** in the terminal. Open `runs/drafts/` in your file manager and compare `local-A03.eml` (Noah’s personalized feedback) with `local-A04.eml` (Priya’s neutral response). All five drafts have blank recipient fields.

### Connect Google

To create a draft in your own Gmail account, start in the `candidate-feedback` folder from step 1 above. You can skip the offline demo. These steps use **Gemini** with no local model download. [Qwen and hybrid options](docs/configuration.md#choose-a-provider) are also available.

#### 1. Get ready

- Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/). Check that `cloudflared --version` prints a version in your terminal.
- Follow **steps 1–4** of the [Google credentials guide with screenshots](docs/google-credentials.md). Save the **Desktop OAuth JSON** outside the repository.
- With the same Google test account, [copy the tracker](https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy). Keep your private copy open.
- Create a [Gemini API key](https://aistudio.google.com/apikey). The wizard will ask for the key and the JSON file separately.

> Use fictional candidates. Gemini receives the interview notes and uses API quota. Keep your tracker, credentials, and `.env` private.

#### 2. Run the setup wizard

```sh
uv run --locked candidate-feedback setup
```

1. Choose **Gemini**, then paste your API key.
2. Paste the URL of **your copy** of the tracker. Enter the path to your downloaded JSON file and sign in with the test account.
3. When the terminal asks you to activate automation, open **Candidate Feedback → Activate Automation** in Sheets. Review the permissions and keep the pairing key visible.
4. Press **Enter** in the terminal, then paste the key at the hidden prompt. The sheet shows it only once.
5. Choose **No** for Langfuse on your first run. Choose **Yes** to check the API key and **Yes** to save `.env`.

After **Saved .env**, install the Google packages using the wizard’s command for Gemini with tracing off.

```sh
uv sync --locked --extra cloud
```

#### 3. Start the app

```sh
uv run --no-sync candidate-feedback start
```

Wait for **Ready for rejection events** and leave the terminal open. In Sheets, select **Candidate Feedback → Check Connection**. You should see **Connected. The edit trigger is active.**

#### 4. Test one rejection

1. On the **Applications** tab, find a row with **Not started** in column G, a blank column H, and a decision other than **Rejected**.
2. Change only that row’s **Decision** in column E to **Rejected**.
3. Open **Gmail → Drafts** to review the email. Confirm that column G now says **Draft created** and column H contains the draft ID. Nothing is sent.

**Stop and restart.** Press **Ctrl+C** to stop. Next time, run only the [start command](#3-start-the-app) from the project folder. Keep one instance running per tracker. Edits made while offline won’t replay.

If the app stops mid-run, check Gmail and Sheets before retrying. A draft can exist even if the ID is missing. [Sign-in help](docs/google-credentials.md#if-youre-stuck) · [Pairing and connection help](integrations/google_sheets/README.md)

## Tests and traces

<details>
<summary>Run the offline checks</summary>

Run these in the project folder after the demo or Google setup.

```sh
uv run --no-sync candidate-feedback batch
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

The batch checks [200 fictional applications](examples/candidates_200.json). Expect **170 triggers, 30 skips, and zero unexpected routes**. Some tests skip when optional dependencies are absent.

</details>

[Set up local Langfuse](integrations/langfuse/README.md) to inspect revisions, fallbacks, and individual tool calls under `draft_agent`. [Explore the evaluation cases](docs/prompt-study.md).

## Code guide

- [Setup](src/candidate_feedback/setup.py) → [Startup](src/candidate_feedback/start.py) → [Webhook](src/candidate_feedback/webhook.py)
- [Workflow](src/candidate_feedback/workflow/graph.py) → [Nodes](src/candidate_feedback/workflow/nodes.py) → [Prompts](src/candidate_feedback/prompts/)
- [Draft agent](src/candidate_feedback/google_workspace/agent.py) → [Tools](src/candidate_feedback/google_workspace/tools.py) → [Google operations](src/candidate_feedback/google_workspace/operations.py)

[MIT License](LICENSE)
