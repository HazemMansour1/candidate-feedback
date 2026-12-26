"""Google Workspace operations for an already connected MCP session."""

from candidate_feedback.schemas import Application, DraftReceipt, EmailDraft

HEADERS = [
    "Application ID",
    "First Name",
    "Email",
    "Position",
    "Decision",
    "Interview Notes",
    "Feedback Status",
    "Draft ID",
]


async def _read_values(sheets, spreadsheet_id: str, range_name: str) -> list:
    result = await sheets.call_tool(
        "get_values", {"spreadsheetId": spreadsheet_id, "range": "Applications!" + range_name}
    )
    if result.isError or result.structuredContent is None:
        raise RuntimeError("Unable to read application tracker")
    return result.structuredContent.get("values", [])


async def read_application(sheets, spreadsheet_id: str, row: int) -> Application:
    """Read a single application after confirming the tracker layout."""
    if row < 2:
        raise ValueError("Expected a data row")

    if await _read_values(sheets, spreadsheet_id, "A1:H1") != [HEADERS]:
        raise ValueError("Unexpected tracker columns")
    rows = await _read_values(sheets, spreadsheet_id, f"A{row}:H{row}")
    if len(rows) != 1 or len(rows[0]) not in (7, 8):
        raise ValueError("Incomplete application row")
    values = rows[0]
    return Application(
        source="sheets",
        tracker_id=spreadsheet_id,
        application_id=values[0],
        first_name=values[1],
        email=values[2],
        position=values[3],
        decision=values[4],
        interview_notes=values[5],
        feedback_status=values[6],
        existing_draft_ref=(values[7] or None) if len(values) == 8 else None,
    )


def require_eligible(application: Application) -> None:
    if (
        application.decision != "Rejected"
        or application.feedback_status != "Not started"
        or application.existing_draft_ref
    ):
        raise ValueError("Application is not eligible")


async def find_application(
    sheets, spreadsheet_id: str, application_id: str
) -> tuple[int, Application]:
    """Resolve a unique application ID and confirm the row has not moved."""
    ids = await _read_values(sheets, spreadsheet_id, "A2:A")
    matches = [
        row
        for row, cells in enumerate(ids, start=2)
        if cells and str(cells[0]).strip() == application_id
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching Application ID")
    current = await read_application(sheets, spreadsheet_id, matches[0])
    if current.application_id != application_id:
        raise RuntimeError("Application moved during draft lookup")
    return matches[0], current


async def check_existing_draft(sheets, application: Application) -> str | None:
    """Look up the registered Draft ID using only the tracker and Application ID."""
    _, current = await find_application(sheets, application.tracker_id, application.application_id)
    if current.existing_draft_ref:
        return current.existing_draft_ref
    # A missing ID alone cannot authorize creating a draft from stale data.
    if current != application:
        raise RuntimeError("Application changed before draft creation")
    return None


async def create_draft(sheets, gmail, application: Application, draft: EmailDraft) -> DraftReceipt:
    """Create one unsent draft after checking the current application in Sheets."""
    require_eligible(application)
    if await check_existing_draft(sheets, application):
        raise ValueError("Draft already registered for this application")
    response = await gmail.call_tool(
        "create_draft",
        {
            "to": [application.email],
            "subject": draft.email_subject,
            "body": draft.email_body,
            "includeSignature": False,
        },
    )
    if response.isError or not response.structuredContent:
        raise RuntimeError("Check Gmail before retrying draft creation")
    created = response.structuredContent
    return DraftReceipt(draft_id=created["id"], view_url=created.get("viewUrl"))


async def verify_draft(
    gmail, application: Application, draft: EmailDraft, receipt: DraftReceipt
) -> None:
    result = await gmail.call_tool(
        "get_draft", {"draftId": receipt.draft_id, "messageFormat": "PLAIN_TEXT"}
    )
    saved = result.structuredContent or {}
    if (
        result.isError
        or saved.get("id") != receipt.draft_id
        or saved.get("toRecipients") != [application.email]
        or saved.get("ccRecipients")
        or saved.get("bccRecipients")
        or saved.get("subject") != draft.email_subject
        or saved.get("plaintextBody", "").replace("\r\n", "\n").strip() != draft.email_body
    ):
        raise RuntimeError("Gmail draft verification failed")


async def mark_created(
    sheets, row: int, application: Application, receipt: DraftReceipt
) -> Application:
    """Recheck the application before writing only the two tracking cells."""
    require_eligible(application)
    if await read_application(sheets, application.tracker_id, row) != application:
        raise RuntimeError("Application changed before tracker update")
    response = await sheets.call_tool(
        "update_values",
        {
            "spreadsheetId": application.tracker_id,
            "range": f"Applications!G{row}:H{row}",
            "values": [["Draft created", receipt.draft_id]],
        },
    )
    if response.isError:
        raise RuntimeError("Unable to update tracker")
    saved = await read_application(sheets, application.tracker_id, row)
    if saved != application.model_copy(
        update={"feedback_status": "Draft created", "existing_draft_ref": receipt.draft_id}
    ):
        raise RuntimeError("Tracker verification failed")
    return saved
