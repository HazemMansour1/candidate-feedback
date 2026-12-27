"""Webhook tests use a fake credential store and never call Google."""

from unittest.mock import AsyncMock, Mock

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from candidate_feedback import webhook

SECRET = "test-only-" * 4
AUTH = {"Authorization": f"Bearer {SECRET}"}
URL = "/webhooks/rejection"
EVENT = {"application_id": "A002", "previous_decision": "Interviewing", "decision": "Rejected"}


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
    response = client.post(URL, json=EVENT | {"previous_decision": previous}, headers=AUTH)
    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    webhook.run_live.assert_awaited_once_with("tracker", "A002", previous_decision=previous)


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": SECRET}]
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
    response = client.post(URL, json=EVENT | changes, headers=AUTH)
    assert response.status_code == 422
    assert "private" not in response.text


def test_missing_secret(monkeypatch):
    vault = Mock()
    vault.get_password.return_value = None
    monkeypatch.setattr(webhook, "credential_store", lambda: vault)
    with pytest.raises(RuntimeError, match="secret"):
        webhook.create_app()


def test_failed_write_blocks_retry(client):
    webhook.run_live.side_effect = TimeoutError()
    assert client.post(URL, json=EVENT, headers=AUTH).status_code == 202
    assert client.post(URL, json=EVENT, headers=AUTH).status_code == 409
    webhook.run_live.assert_awaited_once()


def test_tunnel_health_and_signed_event(client):
    assert client.get("/health").json() == {"instance": client.app.state.instance}
    body = b'{"application_id":"A002","previous_decision":null,"decision":"Rejected"}'
    stamp = int(webhook.time.time())
    signature = webhook.sign(SECRET, f"event:{stamp}:".encode() + body)
    headers = {"Authorization": f"Feedback {stamp}.{signature}", "Content-Type": "application/json"}
    assert client.post(URL, content=body + b" ", headers=headers).status_code == 401
    assert client.post(URL, content=body, headers=headers).status_code == 202
    webhook.run_live.assert_awaited_once()


def test_stale_signed_event(client):
    stamp = int(webhook.time.time()) - 600
    signature = webhook.sign(SECRET, f"event:{stamp}:".encode() + b"{}")
    headers = {"Authorization": f"Feedback {stamp}.{signature}"}
    assert client.post(URL, content=b"{}", headers=headers).status_code == 401
    webhook.run_live.assert_not_awaited()
