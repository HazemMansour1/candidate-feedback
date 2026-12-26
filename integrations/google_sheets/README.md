# Google Sheets trigger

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
