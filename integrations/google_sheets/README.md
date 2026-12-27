# Google Sheets trigger

## Connect your account

1. In Google Cloud, enable the Gmail and Sheets APIs and their MCP APIs.
   Configure the consent screen, add your test account and download an OAuth
   **Desktop app** client JSON. Keep it outside the repository.
2. Create an **Applications** tab with the eight headers below.
3. Run `uv run candidate-feedback setup`, choose a model mode, select Google
   Sheets and Gmail, then enter the spreadsheet URL or ID.
4. On first use, enter the path to the downloaded JSON and approve access in
   your browser. Later, choose **Verify saved login** or sign in again if it expired.

If you close the browser, return to the terminal and press **Esc** or **Q**.
You can retry, continue with local drafts, or exit without saving.

The wizard stores a copy of the client in your user configuration directory
and the refresh token in your OS credential store. These persist separately
even if verification fails or you cancel the final save. The wizard lists Gmail tools and reads only
`Applications!A1:H1`. It saves `.env` after these checks succeed. No draft is
created. After verification, choose tracing preferences and confirm saving.
To check again, run `uv run --extra cloud candidate-feedback google-auth
--tracker YOUR_SHEET_ID`. Add `--login` to sign in again.

## Automatic trigger

The [Apps Script](Code.gs) watches **Applications**. An installable edit trigger
calls `handleDecisionEdit` when a recruiter changes a single cell in column E
to **Rejected**. Header edits, bulk edits and repeat rejections are ignored.

The first row must match [the tracker headers](../../src/candidate_feedback/google_workspace/operations.py) in this order.

| Column | Header | Purpose |
| --- | --- | --- |
| A | Application ID | Unique per application, even if a person applies twice |
| B | First Name | Greeting |
| C | Email | Gmail draft recipient |
| D | Position | Role under review |
| E | Decision | Recruiter changes this to Rejected |
| F | Interview Notes | Evidence for the local model |
| G | Feedback Status | Starts as Not started and becomes Draft created |
| H | Draft ID | Starts empty and stores the verified Gmail draft ID |

Set `WEBHOOK_URL` and `WEBHOOK_TOKEN` in the bound script's private properties.
The current script expects a Cloudflare Quick Tunnel URL ending in
`/webhooks/rejection`. Update the URL if the tunnel restarts.

The [FastAPI receiver](../../src/candidate_feedback/webhook.py) reads the application
ID and previous and current decisions. The workflow reads the latest row via
MCP. The agent checks the registered draft by application ID, verifies the Gmail
draft, then updates G and H. HR reviews every message in Gmail.
