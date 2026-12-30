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
        revise -->|Repeats a rejected draft| neutral
        evaluate -->|Approved| agent["Restricted draft agent"]
        neutral --> agent
    end
    workflow -.->|Optional traces| traces["Langfuse"]
    agent -->|If still eligible and no draft exists| gmail["Gmail MCP · Create and verify draft"]
    gmail --> update["Google Sheets MCP · Save the draft link and status"]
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

The [draft agent](src/candidate_feedback/google_workspace/agent.py) receives an approved email or the neutral fallback. Solid arrows show the order of its [four tools](src/candidate_feedback/google_workspace/tools.py). Dashed arrows show calls to the [Google Workspace MCP servers](src/candidate_feedback/google_workspace/mcp.py).

```mermaid
flowchart TD
    subgraph agent["LangGraph draft agent"]
        check["1. Recheck eligibility"] -->|Eligible| lookup["2. Check for an existing draft"]
        lookup -->|No existing draft| create["3. Create and verify the draft"]
        create -->|Verified| update["4. Save the status and draft link"]
    end
    check -.->|Read application status| sheets["Google Sheets MCP"]
    lookup -.->|Check column H| sheets
    create -.->|Create and read back| gmail["Gmail MCP"]
    update -.->|Write and confirm| sheets
    classDef focus fill:#102d36,stroke:#297b72,color:#fff
    classDef service fill:#dbf5e9,stroke:#258368,color:#11483c
    class check,lookup,create,update focus
    class sheets,gmail service
```

The agent checks for duplicates by **application ID** in Sheets. It reads the Gmail draft back to verify the recipients, subject, and body before saving an **Open draft** link in column H. A changed row or an existing draft stops the workflow. An uncertain write requires human review. The agent never sends email.

## How to run

This guide uses **Gemini** with no local model download. You can also [use Qwen or mix providers](docs/configuration.md#choose-a-provider).

<details>
<summary><strong>Set up with an AI assistant</strong> · Copy the prompt</summary>

Paste this into a coding agent or chat assistant. It will guide you one step at a time. Use your own terminal for sign-in and private inputs.

```text
Set up Candidate Feedback Agent with me, using Gemini. Start now with
the first unfinished step. Our goal is to open one correct, unsent Gmail
draft from a fictional rejection in Google Sheets.

If you can run commands on my computer, do the non-interactive work and
verify it. If you're in a remote workspace or chat only, ask my OS and
shell, then guide me locally. Give me one manual action at a time, the
exact command or link and the expected result. Wait for my answer.

I handle private inputs and permissions. Never request secrets in chat,
inspect .env or credential files, edit source code or send email.

1. Local check
Check git --version, uv --version and cloudflared --version. Help install
missing tools from official sources. Use my checkout or run:
git clone https://github.com/HazemMansour1/candidate-feedback.git
cd candidate-feedback

Stay in the project root. If .env exists, ask before reconfiguring.
For a fresh install, run both commands. Verify the LangGraph and SQLite
checks pass before we spend time setting up Google.
uv sync --locked --extra cloud
uv run --no-sync candidate-feedback check

2. Google setup
Walk me through steps 1–4 of this guide with one Google test account:
https://github.com/HazemMansour1/candidate-feedback/blob/main/docs/google-credentials.md
If you can't open it, have me follow the screenshots. Verify Gmail and
Sheets APIs, both MCP APIs, OAuth consent, test user and Desktop client
with the AI agent option. Keep the JSON outside the repo.
Help me copy this tracker privately and get a Gemini key:
https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy
https://aistudio.google.com/apikey

3. Pairing
Have me run this in my own interactive terminal in the project root:
uv run --no-sync candidate-feedback setup
Guide me through Gemini, API key, my copy's URL, JSON path and login.
When prompted, select Candidate Feedback → Activate Automation in Sheets.
Keep the key visible, press Enter in the terminal and paste the key only
at the hidden prompt. Skip Langfuse, check the API key and save.
Wait for “Saved .env”. Step 1 already installed the cloud packages.

4. Live check
Have me start one instance and leave the terminal open:
uv run --no-sync candidate-feedback start
Wait for “Ready for rejection events”. In Sheets, confirm that
Candidate Feedback → Check Connection reports an active trigger.
Gemini receives the notes and uses quota. Pick a fictional Applications
row with G “Not started”, H empty and E not yet Rejected. Change only
E to Rejected. Verify G becomes “Draft created” and H “Open draft”
opens the right unsent email in Gmail.

If blocked, diagnose from a redacted error. Check Sheets and Gmail before
retrying any edit. Report what passed and what remains unverified.
Explain how to stop (Ctrl+C) and restart (start command only).
```

**If a check fails**

| Symptom | Next step |
| --- | --- |
| No interactive console | Open a terminal on your computer in the project folder and run the setup command there. |
| Google sign-in or tracker check fails | Check the [Google setup guide](docs/google-credentials.md#if-youre-stuck). Confirm the test account can edit your private copy and it has an **Applications** tab. |
| Cloudflare cannot reach the webhook | Check that your network can resolve and reach the temporary `*.trycloudflare.com` address. After the failed process exits, retry the start command. Wait for **Check Connection** before editing. |

</details>

### 1. Get the project

Install [Git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/getting-started/installation/). Open a terminal and run these commands once.

```sh
git clone https://github.com/HazemMansour1/candidate-feedback.git
cd candidate-feedback
```

### 2. Prepare your Google account

- Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/). Check that `cloudflared --version` prints a version in your terminal.
- Follow **steps 1–4** of the [Google credentials guide with screenshots](docs/google-credentials.md). Save the **Desktop OAuth JSON** outside the repository.
- With the same Google test account, [copy the tracker](https://docs.google.com/spreadsheets/d/1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek/copy). Keep your private copy open.
- Create a [Gemini API key](https://aistudio.google.com/apikey). The wizard will ask for the key and the JSON file separately.

> Use fictional candidates. Gemini receives the interview notes and uses API quota. Keep your tracker, credentials, and `.env` private.

### 3. Run the setup wizard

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

### 4. Start the app

```sh
uv run --no-sync candidate-feedback start
```

Wait for **Ready for rejection events** and leave the terminal open. In Sheets, select **Candidate Feedback → Check Connection**. You should see **Connected. The edit trigger is active.**

If you see **Waiting for Cloudflare DNS**, leave the terminal open. The app checks the same address every 10 seconds for up to 15 minutes and shows elapsed time. Restarting requests a new address and starts the wait over. The app updates Sheets only after the public address reaches your local server.

If the wait times out, or you prefer to skip Cloudflare, stop any running instance with **Ctrl+C** and run `uv run --no-sync candidate-feedback start --poll`.

Polling marks the webhook offline in J1 and checks Sheets directly every 15 seconds between runs. Wait for **Ready. Checking Sheets** in the terminal. The Apps Script connection check will show offline and its edit trigger may report errors. Only existing IDs that change from a recognized decision to Rejected between checks are processed. Brief changes between checks can be missed. Run just one instance. Restart normally to restore webhook delivery.

### 5. Test one rejection

1. On the **Applications** tab, find a row with **Not started** in column G, a blank column H, and a decision other than **Rejected**.
2. Change only that row’s **Decision** in column E to **Rejected**.
3. Wait for **Draft created** in column G. Click **Open draft** in column H to review the email in Gmail using the same Google account. Nothing is sent.

**Stop and restart.** Press **Ctrl+C** to stop. Next time, run only the [start command](#4-start-the-app) from the project folder. Keep one instance running per tracker. Edits made while offline won’t replay.

If the app stops mid-run, check Gmail and Sheets before retrying. A draft can exist even if the link is missing. [Sign-in help](docs/google-credentials.md#if-youre-stuck) · [Pairing and connection help](integrations/google_sheets/README.md)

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

- [Setup](src/candidate_feedback/setup.py) → [Startup](src/candidate_feedback/start.py) → [Webhook](src/candidate_feedback/webhook.py)
- [Workflow](src/candidate_feedback/workflow/graph.py) → [Nodes](src/candidate_feedback/workflow/nodes.py) → [Prompts](src/candidate_feedback/prompts/)
- [Draft agent](src/candidate_feedback/google_workspace/agent.py) → [Tools](src/candidate_feedback/google_workspace/tools.py) → [Google operations](src/candidate_feedback/google_workspace/operations.py)

[MIT License](LICENSE)
