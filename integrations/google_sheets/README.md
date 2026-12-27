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

### One-time setup

1. Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/) on PATH. Reserve **Applications!J1** for the tunnel address.
   Keep the tracker private. Use a single running instance per tracker.
2. In **Extensions → Apps Script**, save [Code.gs](Code.gs) in the bound project.
   Existing users replace the old handler once and keep their trigger and token.
   The old `WEBHOOK_URL` property is ignored.
3. Set `WEBHOOK_TOKEN` in Script Properties to a password-manager-generated
   random value (at least 32 characters from A–Z, a–z, digits, hyphen and underscore).
   Never put it in the spreadsheet. On the first start, enter the same value in
   the hidden terminal prompt. It is stored in your OS credential store.
4. Create one installable **From spreadsheet → On edit** trigger for
   `handleDecisionEdit` and authorize it using the tracker account.

### Each session

Run `uv run candidate-feedback start`. If tracing is enabled, Docker must be
running. The launcher starts the local Langfuse stack if needed and leaves
it available for review. Stop it with `uv run python integrations/langfuse/local.py stop`.

The command checks the model providers, Google access, tracker headers and
the public tunnel route before publishing the signed URL in J1. The script
verifies that address on each edit and sends a timestamped signature with
the event instead of the shared secret. Keep the machine clock accurate.
The CLI cannot confirm installation of the trigger. Test one fictional row
after the first setup. There is no automatic replay of edits while offline.

Press Ctrl+C to mark J1 offline, stop the tunnel, and let accepted requests
finish. A new start replaces the old signed address. Check Gmail and Sheets
before retrying an uncertain write. Preserve unresolved IDs across restarts
with `FEEDBACK_REVIEW_IDS` in the shell (space separated).

The [FastAPI receiver](../../src/candidate_feedback/webhook.py) reads the application
ID and previous and current decisions. The workflow reads the latest row via
MCP. The agent checks the registered draft by application ID, verifies the Gmail
draft, then updates G and H. HR reviews every message in Gmail.
