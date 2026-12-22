# Google Sheets event boundary

This directory is reserved for the Apps Script trigger. Step 1 runs entirely
from synthetic events. It has no connection to a Google account.

For the planned **Applications** tab, one row represents one application.
Use the application ID as the lookup key even if someone sorts the tracker.

| Column | Header | Use |
| --- | --- | --- |
| A | Application ID | Stable key for the tracker |
| B–C | First name, Position | Personalization after eligibility |
| D | Decision | A change to Rejected starts processing |
| E | Feedback status | Skip if work is underway, held, drafted or sent |
| F | Next step | Formula owned by the sheet |
| G–H | Interview notes, Email | Private source fields, excluded from edit events |
| I | Gmail draft | Existing draft link prevents a new draft |
| J | Last updated | Agent writeback time |

The future trigger will notify FastAPI of changed IDs. A worker will read the
latest values over Sheets MCP and compare them with the prior decision.
For multi-row edits, inspect each affected application. Start by capturing
a baseline so historical rows do not trigger unexpected drafts.

The files in [examples](../../examples/) represent the **normalized input**
after that read. They are not webhook payloads. The worker will also need a
durable claim per application and a final decision check before Gmail access.
