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
RECEIPT = DraftReceipt(draft_id="r-test")


def session(*responses):
    results = [SimpleNamespace(isError=False, structuredContent=data) for data in responses]
    return SimpleNamespace(call_tool=AsyncMock(side_effect=results))


def tracker(*rows):
    return session(*(item for row in rows for item in ({"values": [HEADERS]}, {"values": [row]})))


def application():
    return asyncio.run(read_application(tracker(ROW), "test-sheet", 2))


def test_read_and_save():
    a = application()
    assert a.existing_draft_ref is None
    gmail = session(
        {"id": "r-test"},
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
    asyncio.run(verify_draft(gmail, a, DRAFT, receipt))
    assert [c.args[0] for c in gmail.call_tool.await_args_list] == ["create_draft", "get_draft"]
    sheets = session(
        {"values": [HEADERS]},
        {"values": [ROW]},
        {},
        {"values": [HEADERS]},
        {"values": [ROW[:6] + ["Draft created", "r-test"]]},
    )
    saved = asyncio.run(mark_created(sheets, 2, a, RECEIPT))
    assert sheets.call_tool.await_args_list[2].args[1]["range"] == "Applications!G2:H2"
    assert saved.existing_draft_ref == "r-test"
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


def test_registered_id_blocks_stale_request():
    gmail = session()
    with pytest.raises(ValueError, match="already registered"):
        asyncio.run(create_draft(lookup([*ROW, "r-existing"]), gmail, application(), DRAFT))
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
    sheets = tracker(["T02", *ROW[1:]])
    with pytest.raises(RuntimeError, match="changed"):
        asyncio.run(mark_created(sheets, 2, application(), RECEIPT))
    assert sheets.call_tool.await_count == 2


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
