"""Exercise the isolated tracker without network calls or live credentials."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from candidate_feedback.composio import bridge, trial, workspace
from candidate_feedback.google_workspace import operations
from candidate_feedback.schemas import EmailDraft


def demo():
    return workspace.ComposioWorkspace(None, {}, "owner@example.com", "test", "Sheet1")


def test_only_new_transitions_by_id(monkeypatch):
    ws = demo()
    header = trial.HEADERS[:5]
    first, second, third = [r[:5] for r in trial.ROWS[:3]]
    first[4] = "Rejected"
    ws.read = AsyncMock(
        side_effect=[
            [header, first, second],
            [header, second, first, [*third[:4], "Rejected"]],
            [header, first, [*second[:4], "Rejected"]],
        ]
    )
    monkeypatch.setattr(trial.asyncio, "sleep", AsyncMock())
    run = AsyncMock(return_value={"outcome": "completed", "reason": "OK"})
    monkeypatch.setattr(trial, "run_google", run)
    asyncio.run(trial.watch(ws, None, None, once=True))
    run.assert_awaited_once_with(
        ws, ws, "test", second[0], None, previous_decision="Interviewing", observer=None
    )


def test_duplicate_id_stops_polling():
    row = trial.ROWS[0][:5]
    with pytest.raises(ValueError, match="Duplicate"):
        trial.decisions([trial.HEADERS[:5], row, row])


def test_mismatched_accounts_cannot_run(monkeypatch):
    def connected(email):
        return {
            "accounts": [
                {
                    "id": "id",
                    "alias": "feedback-try",
                    "status": "active",
                    "user_info": {"email": email},
                }
            ]
        }

    result = {"gmail": connected("owner@example.com"), "googlesheets": connected("b@example.com")}
    monkeypatch.setattr(
        bridge, "call", AsyncMock(return_value={"successful": True, "data": {"results": result}})
    )
    with pytest.raises(RuntimeError, match="do not match"):
        asyncio.run(bridge.verify(None, "owner@example.com"))


def test_no_send_tool():
    with pytest.raises(RuntimeError, match="allowlist"):
        asyncio.run(bridge.execute(None, {}, "GMAIL_SEND_EMAIL"))


def test_reject_wrong_tracker_and_non_demo_rows(monkeypatch):
    ws = demo()
    with pytest.raises(ValueError, match="tracker"):
        asyncio.run(ws.read("other", "A1"))
    row = trial.ROWS[0].copy()
    row[2] = "person@example.org"
    ws.read = AsyncMock(side_effect=[[trial.HEADERS], [row]])
    with pytest.raises(ValueError, match="fictional"):
        asyncio.run(operations.read_application(ws, "test", 2))


def test_uncertain_write_is_not_retried(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    ws = demo()
    row = trial.ROWS[0].copy()
    row[4] = "Rejected"
    ws.read = AsyncMock(side_effect=[[trial.HEADERS], [row], [[row[0]]], [trial.HEADERS], [row]])
    app = asyncio.run(operations.read_application(ws, "test", 2))
    draft = EmailDraft(email_subject="Update", email_body="Hello")
    call = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(workspace, "execute", call)
    with pytest.raises(TimeoutError):
        asyncio.run(operations.create_draft(ws, ws, app, draft))
    with pytest.raises(FileExistsError):
        asyncio.run(ws.create(app, draft))
    call.assert_awaited_once()


@pytest.mark.parametrize(
    "labels,headers",
    [(["DRAFT"], []), (["SENT"], []), (["DRAFT"], [{"name": "Bcc", "value": "other@example.com"}])],
)
def test_read_back_and_link(monkeypatch, labels, headers):
    ws = demo()
    msg = {
        "labelIds": labels,
        "messageId": "afe101",
        "to": "a@example.com",
        "subject": "Update",
        "messageText": "Hello",
        "payload": {"headers": headers},
    }
    monkeypatch.setattr(workspace, "execute", AsyncMock(return_value={"id": "r1", "message": msg}))
    receipt = workspace.DraftReceipt(draft_id="r1")
    draft = EmailDraft(email_subject="Update", email_body="Hello")
    task = operations.verify_draft(ws, SimpleNamespace(email=msg["to"]), draft, receipt)
    if headers or "SENT" in labels:
        with pytest.raises(RuntimeError):
            asyncio.run(task)
        return
    saved = asyncio.run(task)
    assert str(saved.view_url).endswith("authuser=owner%40example.com#drafts?compose=afe101")
    ws.write = AsyncMock()
    ws.read = AsyncMock(return_value=[["wrong destination"]])
    with pytest.raises(RuntimeError, match="verification"):
        asyncio.run(ws.register(2, saved, "Open draft"))
    ws.write.assert_awaited_once_with(
        "G2:H2", [["Draft created", f'=HYPERLINK("{saved.view_url}","Open draft")']], formula=True
    )
