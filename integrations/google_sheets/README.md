# Google Sheets trigger

## Connect your account

1. Follow the [setup wizard](../../README.md#how-to-run) to make a private tracker copy. Connect only Gmail and Google Sheets through Composio with the same Google account. Leave unrelated permissions unchecked.
2. Choose **Candidate Feedback → Activate Automation** in your copy. Reload if the menu is missing. If Google shows an unverified app warning, [review the script and permissions](../../README.md#2-activate-automation) before proceeding.
3. Keep the key dialog open, press Enter in the terminal and paste the key at the hidden prompt. The key is shown once and stored in Script Properties and your OS credential store.
4. Save your settings, run `uv run candidate-feedback start`, wait for **Ready** and choose **Candidate Feedback → Check Connection**.

Keep your copy private. Editors can change the script and access its secrets.
Use one account and one running instance per copy. Keep J1 (signed tunnel address) and K1 (verification value) intact.
To replace a lost key, stop the app, choose **Disable Automation** with the original account, then run setup and activate again. Rotating the key disconnects the previous installation.

If you use `setup --google`, follow the [direct Google OAuth guide](../../docs/google-credentials.md).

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
| F | Interview Notes | Input to the configured sanitizer. Gemini sends this field to Google |
| G | Feedback Status | Starts as Not started and becomes Draft created |
| H | Draft Link | Starts empty. Click **Open draft** to review the verified message in Gmail. |

Sign in to the mailbox that created the draft. The link does not grant mailbox access.
Older copies with **Draft ID** in H1 still work. The first new draft renames that
header to **Draft Link**. Existing IDs and links both prevent duplicate drafts.
If Gmail returns no usable link, check the mailbox before retrying.

### Existing manual trackers only

Skip these steps for template copies. Leave K1 blank for manual trackers.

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
the event. Keep the machine clock accurate. The receiver accepts signed
events up to 4 KiB and within five minutes of its clock. It ignores a repeated
signature during that window while running. Older scripts that send the token
directly must be updated to [Code.gs](Code.gs).
Use **Candidate Feedback > Check Connection** to verify the trigger and webhook.
Edits made while offline are not replayed.

Press Ctrl+C to mark J1 offline, stop the tunnel, and let accepted requests
finish. A new start replaces the old signed address.

**After a crash or an uncertain write**, check Gmail and Sheets before retrying.
A draft may exist even if the sheet update failed. Pending events and the list
of unresolved writes are held in memory. To block unresolved application IDs
on the next start, set `FEEDBACK_REVIEW_IDS` in the shell (space separated).
Only the webhook uses that list. Avoid manual `google-run` retries until you
have checked the draft.

The [FastAPI receiver](../../src/candidate_feedback/webhook.py) reads the application
ID and previous and current decisions. The workflow reads the latest row via
MCP. The agent checks the registered draft by application ID, verifies the Gmail
draft, then writes the status and link together and checks the saved destination. HR reviews every message in Gmail.
