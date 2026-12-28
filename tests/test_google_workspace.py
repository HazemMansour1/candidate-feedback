"""Check MCP operations without using a live mailbox or spreadsheet."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from candidate_feedback.google_workspace.operations import (
    HEADERS,
    check_existing_draft,
    create_draft,
    mark_created,
    read_application,
    verify_draft,
)
from candidate_feedback.schemas import DraftReceipt, EmailDraft

ROW = ["T01", "Sam", "sam@example.com", "Analyst", "Rejected", "", "Not started"]
DRAFT = EmailDraft(email_subject="Update", email_body="Hi Sam,\n\nThank you.")
URL = "https://mail.google.com/mail/u/0/#drafts?compose=example"
RECEIPT = DraftReceipt(draft_id="r-test", view_url=URL)


def draft_cell(label="Draft Link", url=None):
    cell = {"formattedValue": label, "hyperlink": url}
    tab = {
        "properties": {"sheetId": 42, "title": "Applications"},
        "data": [{"rowData": [{"values": [cell]}]}],
    }
    return {"content": {"sheets": [tab]}}


def session(*responses):
    results = [SimpleNamespace(isError=False, structuredContent=data) for data in responses]
    return SimpleNamespace(call_tool=AsyncMock(side_effect=results))


def tracker(*rows):
    return session(*(item for row in rows for item in ({"values": [HEADERS]}, {"values": [row]})))


def application():
    return asyncio.run(read_application(tracker(ROW), "test-sheet", 2))


@pytest.mark.parametrize("header", ["Draft Link", "Draft ID"])
def test_read_and_save(header):
    a = application()
    assert a.existing_draft_ref is None
    gmail = session(
        {"id": "r-test", "viewUrl": URL},
        {
            "id": "r-test",
            "toRecipients": [a.email],
            "subject": "Update",
            "plaintextBody": "Hi Sam,\r\n\r\nThank you.",
        },
    )
    receipt = asyncio.run(create_draft(lookup(ROW), gmail, a, DRAFT))
    assert receipt == RECEIPT
    assert gmail.call_tool.await_count == 1
    receipt = asyncio.run(verify_draft(gmail, a, DRAFT, receipt))
    assert [c.args[0] for c in gmail.call_tool.await_args_list] == ["create_draft", "get_draft"]
    sheets = session(
        draft_cell(header),
        {"values": [[*HEADERS[:-1], header]]},
        {"values": [ROW]},
        {},
        {"values": [HEADERS]},
        {"values": [ROW[:6] + ["Draft created", "Open draft"]]},
        draft_cell("Open draft", URL),
    )
    saved = asyncio.run(mark_created(sheets, 2, a, receipt))
    method, args = sheets.call_tool.await_args_list[3].args
    assert method == "update_spreadsheet"
    changes = args["requests"]
    update = changes[0]["updateCells"]
    assert update["start"] == {"sheetId": 42, "rowIndex": 1, "columnIndex": 6}
    status, link = update["rows"][0]["values"]
    assert status["userEnteredValue"]["stringValue"] == "Draft created"
    assert link["userEnteredValue"]["stringValue"] == "Open draft"
    assert link["textFormatRuns"][0]["format"]["link"]["uri"] == URL
    assert "r-test" not in repr(args)
    assert len(changes) == (2 if header == "Draft ID" else 1)
    if header == "Draft ID":
        assert changes[1]["updateCells"]["start"]["rowIndex"] == 0
        assert "Draft Link" in str(changes[1])
    assert saved.existing_draft_ref == "Open draft"
    with pytest.raises(ValueError):
        asyncio.run(create_draft(sheets, gmail, saved, DRAFT))
    assert gmail.call_tool.await_count == 2


def lookup(row, ids=None):
    return session({"values": ids or [[row[0]]]}, {"values": [HEADERS]}, {"values": [row]})


def test_same_email_and_role_different_application():
    first = ROW[:6] + ["Draft created", "r-first"]
    second = ["T02", *ROW[1:]]
    ids = [["T01"], [], ["T02"]]
    assert asyncio.run(check_existing_draft(lookup(first, ids), application())) == "r-first"
    sheets = lookup(second, ids)
    gmail = session({"id": "r-second"})
    other = application().model_copy(update={"application_id": "T02"})
    receipt = asyncio.run(create_draft(sheets, gmail, other, DRAFT))
    assert receipt.draft_id == "r-second"
    assert sheets.call_tool.await_args_list[-1].args[1]["range"] == "Applications!A4:H4"
    gmail.call_tool.assert_awaited_once_with(
        "create_draft",
        {
            "to": [other.email],
            "subject": DRAFT.email_subject,
            "body": DRAFT.email_body,
            "includeSignature": False,
        },
    )


@pytest.mark.parametrize("reference", ["r-existing", "Open draft", URL])
def test_registered_draft_blocks_stale_request(reference):
    gmail = session()
    with pytest.raises(ValueError, match="already registered"):
        asyncio.run(create_draft(lookup([*ROW, reference]), gmail, application(), DRAFT))
    gmail.call_tool.assert_not_awaited()


@pytest.mark.parametrize("ids", [[["T02"]], [["T01"], ["T01"]]])
def test_missing_or_duplicate_id(ids):
    gmail = session()
    with pytest.raises(ValueError, match="exactly one"):
        asyncio.run(create_draft(lookup(ROW, ids), gmail, application(), DRAFT))
    gmail.call_tool.assert_not_awaited()


@pytest.mark.parametrize("row", [["T02", *ROW[1:]], [*ROW[:4], "Offer", *ROW[5:]]])
def test_changed_before_creation(row):
    gmail = session()
    with pytest.raises(RuntimeError, match="Application"):
        asyncio.run(create_draft(lookup(row, [["T01"]]), gmail, application(), DRAFT))
    gmail.call_tool.assert_not_awaited()


def test_changed_application():
    sheets = session(draft_cell(), {"values": [HEADERS]}, {"values": [["T02", *ROW[1:]]]})
    with pytest.raises(RuntimeError, match="changed"):
        asyncio.run(mark_created(sheets, 2, application(), RECEIPT))
    assert sheets.call_tool.await_count == 3


def test_wrong_recipient():
    gmail = session(
        {
            "id": "r-test",
            "toRecipients": ["other@example.com"],
            "subject": "Update",
            "plaintextBody": DRAFT.email_body,
        },
    )
    with pytest.raises(RuntimeError, match="verification"):
        asyncio.run(verify_draft(gmail, application(), DRAFT, RECEIPT))


def test_link_from_verified_gmail_response():
    saved = {
        "id": "r-test",
        "toRecipients": [ROW[2]],
        "subject": DRAFT.email_subject,
        "plaintextBody": DRAFT.email_body,
        "viewUrl": URL,
    }
    created = DraftReceipt(draft_id="r-test")
    assert asyncio.run(verify_draft(session(saved), application(), DRAFT, created)) == RECEIPT
    for invalid in (None, "https://other.example.com/drafts", "http://mail.google.com/mail/"):
        with pytest.raises((ValueError, RuntimeError)):
            asyncio.run(
                verify_draft(session(saved | {"viewUrl": invalid}), application(), DRAFT, created)
            )


def test_missing_link_never_writes_id():
    sheets = session()
    with pytest.raises(ValueError, match="link"):
        asyncio.run(mark_created(sheets, 2, application(), DraftReceipt(draft_id="r-test")))
    sheets.call_tool.assert_not_awaited()


def test_wrong_link_target_fails_verification():
    sheets = session(
        draft_cell(),
        {"values": [HEADERS]},
        {"values": [ROW]},
        {},
        {"values": [HEADERS]},
        {"values": [ROW[:6] + ["Draft created", "Open draft"]]},
        draft_cell("Open draft", URL + "wrong"),
    )
    with pytest.raises(RuntimeError, match="verification"):
        asyncio.run(mark_created(sheets, 2, application(), RECEIPT))
