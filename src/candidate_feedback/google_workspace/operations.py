"""Google Workspace operations for an already connected MCP session."""

from candidate_feedback.composio.workspace import ComposioWorkspace
from candidate_feedback.schemas import Application, DraftReceipt, EmailDraft

HEADERS = [
    "Application ID",
    "First Name",
    "Email",
    "Position",
    "Decision",
    "Interview Notes",
    "Feedback Status",
    "Draft Link",
]


DRAFT_LABEL = "Open draft"


def valid_headers(rows: list) -> bool:
    """Older private copies still use Draft ID. Either value in H blocks duplicates."""
    return rows == [HEADERS] or rows == [[*HEADERS[:-1], "Draft ID"]]


async def _read_values(sheets, spreadsheet_id: str, range_name: str) -> list:
    if isinstance(sheets, ComposioWorkspace):
        return await sheets.read(spreadsheet_id, range_name)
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

    if not valid_headers(await _read_values(sheets, spreadsheet_id, "A1:H1")):
        raise ValueError("Unexpected tracker columns")
    rows = await _read_values(sheets, spreadsheet_id, f"A{row}:H{row}")
    if len(rows) != 1 or len(rows[0]) not in (7, 8):
        raise ValueError("Incomplete application row")
    values = rows[0]
    if isinstance(sheets, ComposioWorkspace) and not str(values[2]).endswith("@example.com"):
        raise ValueError("Use only fictional example.com addresses in the Composio trial")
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
    """Check for a link or legacy ID on this application, regardless of the email address."""
    _, current = await find_application(sheets, application.tracker_id, application.application_id)
    if current.existing_draft_ref:
        return current.existing_draft_ref
    # An empty cell alone cannot authorize creating a draft from stale data.
    if current != application:
        raise RuntimeError("Application changed before draft creation")
    return None


async def create_draft(sheets, gmail, application: Application, draft: EmailDraft) -> DraftReceipt:
    """Create one unsent draft after checking the current application in Sheets."""
    require_eligible(application)
    if await check_existing_draft(sheets, application):
        raise ValueError("Draft already registered for this application")
    if isinstance(gmail, ComposioWorkspace):
        return await gmail.create(application, draft)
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
) -> DraftReceipt:
    if isinstance(gmail, ComposioWorkspace):
        saved = await gmail.get_draft(receipt.draft_id)
    else:
        result = await gmail.call_tool(
            "get_draft", {"draftId": receipt.draft_id, "messageFormat": "PLAIN_TEXT"}
        )
        if result.isError:
            raise RuntimeError("Gmail draft verification failed")
        saved = result.structuredContent or {}
    if (
        saved.get("id") != receipt.draft_id
        or saved.get("toRecipients") != [application.email]
        or saved.get("ccRecipients")
        or saved.get("bccRecipients")
        or saved.get("subject") != draft.email_subject
        or saved.get("plaintextBody", "").replace("\r\n", "\n").strip() != draft.email_body
    ):
        raise RuntimeError("Gmail draft verification failed")
    verified = DraftReceipt(
        draft_id=receipt.draft_id, view_url=saved.get("viewUrl") or receipt.view_url
    )
    if verified.view_url is None:
        raise RuntimeError("Gmail did not provide a draft link. Check Gmail before retrying.")
    return verified


async def _draft_cell(sheets, spreadsheet_id: str, row: int) -> tuple[int, dict]:
    """Resolve the Applications tab by name and read one cell's displayed text and link."""
    result = await sheets.call_tool(
        "get_spreadsheet",
        {
            "spreadsheetId": spreadsheet_id,
            "ranges": [f"Applications!H{row}"],
            "fields": [
                "sheets.properties.sheetId",
                "sheets.properties.title",
                "sheets.data.rowData.values.formattedValue",
                "sheets.data.rowData.values.hyperlink",
            ],
        },
    )
    if result.isError or not result.structuredContent:
        raise RuntimeError("Cannot read the draft link column")
    (tab,) = result.structuredContent["content"]["sheets"]
    if tab["properties"]["title"] != "Applications":
        raise RuntimeError("Unexpected tracker tab")
    return tab["properties"]["sheetId"], tab["data"][0]["rowData"][0]["values"][0]


def _write_cells(tab_id: int, row: int, column: int, *values: dict) -> dict:
    """Update only cell contents, preserving the tracker's styling and validation."""
    return {
        "updateCells": {
            "start": {"sheetId": tab_id, "rowIndex": row - 1, "columnIndex": column - 1},
            "rows": [{"values": list(values)}],
            "fields": "userEnteredValue,textFormatRuns",
        }
    }


def _draft_link(receipt: DraftReceipt) -> dict:
    if receipt.view_url is None:
        raise ValueError("A Gmail draft link is required")
    return {
        "userEnteredValue": {"stringValue": DRAFT_LABEL},
        "textFormatRuns": [{"startIndex": 0, "format": {"link": {"uri": str(receipt.view_url)}}}],
    }


async def mark_created(
    sheets, row: int, application: Application, receipt: DraftReceipt
) -> Application:
    """Save the status and clickable link together, then verify the actual destination."""
    require_eligible(application)
    if isinstance(sheets, ComposioWorkspace):
        tracker = application.tracker_id
        if await read_application(sheets, tracker, row) != application:
            raise RuntimeError("Application changed before tracker update")
        await sheets.register(row, receipt, DRAFT_LABEL)
        saved = await read_application(sheets, tracker, row)
        if saved != application.model_copy(
            update={"feedback_status": "Draft created", "existing_draft_ref": DRAFT_LABEL}
        ):
            raise RuntimeError("Tracker verification failed")
        return saved

    link = _draft_link(receipt)
    tracker = application.tracker_id
    tab_id, header = await _draft_cell(sheets, tracker, 1)
    if await read_application(sheets, tracker, row) != application:
        raise RuntimeError("Application changed before tracker update")
    status = {"userEnteredValue": {"stringValue": "Draft created"}}
    requests = [_write_cells(tab_id, row, 7, status, link)]
    if header["formattedValue"] == "Draft ID":
        requests.append(
            _write_cells(tab_id, 1, 8, {"userEnteredValue": {"stringValue": HEADERS[-1]}})
        )
    response = await sheets.call_tool(
        "update_spreadsheet", {"spreadsheetId": tracker, "requests": requests}
    )
    if response.isError:
        raise RuntimeError("Unable to update tracker")
    saved = await read_application(sheets, tracker, row)
    _, cell = await _draft_cell(sheets, tracker, row)
    expected = application.model_copy(
        update={"feedback_status": "Draft created", "existing_draft_ref": DRAFT_LABEL}
    )
    if saved != expected or cell.get("hyperlink") != str(receipt.view_url):
        raise RuntimeError("Tracker verification failed")
    return saved
