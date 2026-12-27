"""Webhook tests use a fake credential store and never call Google."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from candidate_feedback import webhook

SECRET = "test-only-" * 4
URL = "/webhooks/rejection"
EVENT = {"application_id": "A002", "previous_decision": "Interviewing", "decision": "Rejected"}


def signed(body, *, stamp=None):
    stamp = int(webhook.time.time()) if stamp is None else stamp
    signature = webhook.sign(SECRET, f"event:{stamp}:".encode() + body)
    return {"Authorization": f"Feedback {stamp}.{signature}", "Content-Type": "application/json"}


def post_event(client, event):
    body = json.dumps(event).encode()
    return client.post(URL, content=body, headers=signed(body))


@pytest.fixture
def client(monkeypatch):
    vault = Mock()
    vault.get_password.return_value = SECRET
    monkeypatch.setattr(webhook, "credential_store", lambda: vault)
    monkeypatch.setattr(webhook, "Settings", lambda: Mock(spreadsheet_id="tracker"))
    monkeypatch.setattr(webhook, "run_live", AsyncMock(return_value={"outcome": "completed"}))
    with TestClient(webhook.create_app()) as client:
        yield client


@pytest.mark.parametrize("previous", ["Interviewing", None])
def test_validated(client, previous):
    response = post_event(client, EVENT | {"previous_decision": previous})
    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    webhook.run_live.assert_awaited_once_with("tracker", "A002", previous_decision=previous)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": f"Bearer {SECRET}"},
        {"Authorization": SECRET},
        {"Authorization": "Feedback 123.invalid"},
    ],
)
def test_auth_before_parsing(client, headers):
    assert client.post(URL, content=b"{", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "changes",
    [
        {"decision": "Offer"},
        {"previous_decision": "Rejected"},
        {"application_id": " "},
        {"previous_decision": "unknown"},
        {"interview_notes": "private"},
    ],
)
def test_invalid_event(client, changes):
    response = post_event(client, EVENT | changes)
    assert response.status_code == 422
    assert "private" not in response.text


def test_missing_secret(monkeypatch):
    monkeypatch.setattr(webhook, "Settings", lambda: Mock(spreadsheet_id="tracker"))
    vault = Mock()
    vault.get_password.return_value = None
    monkeypatch.setattr(webhook, "credential_store", lambda: vault)
    with pytest.raises(RuntimeError, match="secret"):
        webhook.create_app()


def test_failed_write_blocks_retry(client):
    webhook.run_live.side_effect = TimeoutError()
    assert post_event(client, EVENT).status_code == 202
    assert post_event(client, EVENT).status_code == 409
    webhook.run_live.assert_awaited_once()


def test_tunnel_health_and_signed_event(client):
    assert client.get("/health").json() == {"instance": client.app.state.instance}
    body = b'{"application_id":"A002","previous_decision":null,"decision":"Rejected"}'
    headers = signed(body)
    assert client.post(URL, content=body + b" ", headers=headers).status_code == 401
    assert client.post(URL, content=body, headers=headers).status_code == 202
    webhook.run_live.assert_awaited_once()

    replay = client.post(URL, content=body, headers=headers)
    assert replay.status_code == 202 and replay.json() == {"status": "duplicate"}
    webhook.run_live.assert_awaited_once()


@pytest.mark.parametrize("offset", [-600, 600])
def test_stale_signed_event(client, offset):
    headers = signed(b"{}", stamp=int(webhook.time.time()) + offset)
    assert client.post(URL, content=b"{}", headers=headers).status_code == 401
    webhook.run_live.assert_not_awaited()


def test_duplicate_authorization_headers(client):
    body = json.dumps(EVENT).encode()
    header = ("Authorization", signed(body)["Authorization"])
    assert client.post(URL, content=body, headers=[header, header]).status_code == 401
    webhook.run_live.assert_not_awaited()


def test_oversized_event(client):
    body = b"x" * (webhook.MAX_EVENT_BYTES + 1)
    response = client.post(URL, content=iter([body[:1000], body[1000:]]), headers=signed(body))
    assert response.status_code == 413
    webhook.run_live.assert_not_awaited()


def test_new_edit_after_skip_and_expiry(client, monkeypatch):
    now = int(webhook.time.time())
    monkeypatch.setattr(webhook.time, "time", lambda: now)
    webhook.run_live.return_value = {"outcome": "skip"}
    assert post_event(client, EVENT).json()["status"] == "accepted"
    now += webhook.MAX_SKEW + 1
    assert post_event(client, EVENT).json()["status"] == "accepted"
    assert webhook.run_live.await_count == 2
