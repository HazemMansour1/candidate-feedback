"""Exercise the isolated tracker without network calls or live credentials."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from candidate_feedback.composio import automation, bridge, workspace
from candidate_feedback.google_workspace import operations
from candidate_feedback.schemas import EmailDraft

ROW = [
    "C01",
    "Lobna",
    "lobna.demo@example.com",
    "QA Engineer",
    "Interviewing",
    "Good software fundamentals.",
    "Not started",
]


def demo():
    return workspace.ComposioWorkspace(None, {}, "owner@example.com", "test", "Applications")


@pytest.mark.parametrize("alias", ["feedback-try", "candidate-feedback-abcd"])
def test_mismatched_accounts_cannot_run(monkeypatch, alias):
    def connected(email):
        return {
            "accounts": [
                {
                    "id": "id",
                    "alias": alias,
                    "status": "active",
                    "user_info": {"email": email},
                }
            ]
        }

    result = {"gmail": connected("owner@example.com"), "googlesheets": connected("b@example.com")}
    monkeypatch.setattr(
        bridge, "call", AsyncMock(return_value={"successful": True, "data": {"results": result}})
    )
    assert asyncio.run(bridge.connections(None, "owner@example.com")) == {"gmail": "id"}
    with pytest.raises(RuntimeError, match="do not match"):
        asyncio.run(bridge.verify(None, "owner@example.com"))


@pytest.mark.parametrize("reverse", [True, False])
def test_match_address_before_using_labels(monkeypatch, reverse):
    def account(key, alias=None, email="Owner@example.com", status="active"):
        return {"id": key, "alias": alias, "status": status, "user_info": {"email": email}}

    gmail = [account("personal", "custom"), account("app", "candidate-feedback-123")]
    sheets = [
        account("other", "feedback-try", "other@example.com"),
        account("expired", "candidate-feedback", status="expired"),
        account("unknown", email=None),
        account("sheet", "custom"),
        account("sheet"),
    ]
    if reverse:
        gmail.reverse()
        sheets.reverse()
    result = {"gmail": {"accounts": gmail}, "googlesheets": {"accounts": sheets}}
    monkeypatch.setattr(
        bridge, "call", AsyncMock(return_value={"successful": True, "data": {"results": result}})
    )
    assert asyncio.run(bridge.verify(None, "owner@example.com")) == {
        "gmail": "app",
        "googlesheets": "sheet",
    }
    sheets.append(account("another"))
    with pytest.raises(RuntimeError, match="Multiple active Google Sheets"):
        asyncio.run(bridge.verify(None, "owner@example.com"))
    gmail.append(account("older", "feedback-try"))
    with pytest.raises(RuntimeError, match="Multiple active Gmail"):
        asyncio.run(bridge.verify(None, "owner@example.com"))


def test_no_send_tool():
    with pytest.raises(RuntimeError, match="allowlist"):
        asyncio.run(bridge.execute(None, {}, "GMAIL_SEND_EMAIL"))


def test_draft_for_another_domain_only_on_paired_tracker(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    ws = demo()
    with pytest.raises(ValueError, match="tracker"):
        asyncio.run(ws.read("other", "A1"))
    row = ROW.copy()
    row[2] = "person@example.org"
    row[4] = "Rejected"
    ws.read = AsyncMock(
        side_effect=[[automation.HEADERS], [row], [[row[0]]], [automation.HEADERS], [row]]
    )
    app = asyncio.run(operations.read_application(ws, "test", 2))
    draft = EmailDraft(email_subject="Update", email_body="Hello")
    execute = AsyncMock(return_value={"id": "draft1"})
    monkeypatch.setattr(workspace, "execute", execute)
    with pytest.raises(ValueError, match="tracker"):
        asyncio.run(ws.create(app.model_copy(update={"tracker_id": "other"}), draft))
    asyncio.run(operations.create_draft(ws, ws, app, draft))
    execute.assert_awaited_once()
    assert execute.await_args.args[2] == "GMAIL_CREATE_EMAIL_DRAFT"
    assert execute.await_args.kwargs["recipient_email"] == row[2]


def test_uncertain_write_is_not_retried(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    ws = demo()
    row = ROW.copy()
    row[4] = "Rejected"
    ws.read = AsyncMock(
        side_effect=[[automation.HEADERS], [row], [[row[0]]], [automation.HEADERS], [row]]
    )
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


def test_only_private_template_copies():
    assert (
        automation.tracker_id("https://docs.google.com/spreadsheets/d/abcdef12345/edit")
        == "abcdef12345"
    )
    with pytest.raises(ValueError):
        automation.tracker_id(automation.TEMPLATE_ID)


def test_composio_publishes_and_clears_only_its_own_signed_route(monkeypatch):
    from contextlib import nullcontext

    from candidate_feedback.start import OFFLINE, _record

    ws = demo()
    url = "https://demo.trycloudflare.com/webhooks/rejection"
    record = _record(url, "secret")
    head = [[*operations.HEADERS, "", OFFLINE, "CF1:marker"]]
    ws.read = AsyncMock(
        side_effect=[
            head,
            [[OFFLINE]],
            [[record]],
            head,
            [["newer"]],
            head,
            [[record]],
            [[OFFLINE]],
        ]
    )
    ws.write = AsyncMock()
    monkeypatch.setattr(automation, "workspace", lambda data: nullcontext(ws))
    monkeypatch.setattr(automation, "pair_tracker", lambda *a, **kw: None)
    asyncio.run(automation.publish({}, record, "secret"))
    asyncio.run(automation.publish({}, record, "secret", stop=True))
    asyncio.run(automation.publish({}, record, "secret", stop=True))
    assert [c.args for c in ws.write.await_args_list] == [("J1", [[record]]), ("J1", [[OFFLINE]])]


def test_inactive_tracker_cannot_publish(monkeypatch):
    from contextlib import nullcontext

    ws = demo()
    ws.read = AsyncMock(return_value=[[*operations.HEADERS, "", "", "CF1:inactive"]])
    ws.write = AsyncMock()
    monkeypatch.setattr(automation, "workspace", lambda data: nullcontext(ws))
    with pytest.raises(ValueError, match="Activate Automation"):
        asyncio.run(automation.publish({}, "address", "token"))
    ws.write.assert_not_awaited()


@pytest.mark.parametrize("legacy", [False, True])
def test_composio_signed_webhook_runs_once(monkeypatch, tmp_path, legacy):
    import json
    import time
    from contextlib import contextmanager, nullcontext
    from unittest.mock import Mock

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from candidate_feedback import webhook

    cfg = tmp_path / "config.json"
    data = {"address": "owner@example.com", "sheet": "tracker123456", "tab": "Applications"}
    if legacy:
        cfg.write_text(json.dumps(data))
    else:
        # The new wizard settings must take precedence over any legacy configuration file.
        cfg.write_text("stale")
        (tmp_path / ".env").write_text(
            "FEEDBACK_COMPOSIO_ACCOUNT=owner@example.com\nFEEDBACK_SPREADSHEET_ID=tracker123456\n"
        )
    monkeypatch.setattr(automation, "CONFIG", cfg)
    vault = Mock()
    token = "example-token-" * 3
    vault.get_password.return_value = token
    monkeypatch.setattr(automation, "credential_store", lambda: vault)
    monkeypatch.setattr(webhook, "credential_store", lambda: vault)
    monkeypatch.setattr(automation.shutil, "which", lambda exe: "cloudflared")
    provider = object()
    monkeypatch.setattr(automation, "ModelProvider", lambda settings: provider)
    monkeypatch.setattr(automation, "check_models", lambda settings: None)
    run = AsyncMock(return_value={"outcome": "completed"})
    monkeypatch.setattr(automation, "process", run)
    monkeypatch.setattr(webhook, "run_live", AsyncMock())

    @contextmanager
    def server(app, *, port):
        assert port == automation.PORT
        with TestClient(app) as client:
            body = json.dumps(
                {
                    "application_id": "C03",
                    "previous_decision": "Interviewing",
                    "decision": "Rejected",
                }
            ).encode()
            path = "/webhooks/rejection"
            assert client.post(path, content=body).status_code == 401
            run.assert_not_awaited()
            stamp = str(int(time.time()))
            signature = webhook.sign(token, f"event:{stamp}:".encode() + body)
            headers = {"Authorization": f"Feedback {stamp}.{signature}"}
            assert client.post(path, content=body, headers=headers).json()["status"] == "accepted"
            assert client.post(path, content=body, headers=headers).json()["status"] == "duplicate"
            yield Mock(), app.state.instance

    monkeypatch.setattr(automation, "_server", server)
    monkeypatch.setattr(
        automation,
        "_tunnel",
        lambda *a, **kw: nullcontext((Mock(), "https://test.trycloudflare.com/webhooks/rejection")),
    )
    monkeypatch.setattr(automation, "publish", AsyncMock())
    automation.start(True)
    run.assert_awaited_once_with(data, "C03", "Interviewing", provider)
    webhook.run_live.assert_not_awaited()
    assert automation.publish.await_count == 2
    assert automation.publish.await_args.kwargs == {"stop": True}
