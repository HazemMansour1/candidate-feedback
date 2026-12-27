"""Exercise startup and shutdown without opening a tunnel or editing Sheets."""

import asyncio
import sys
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

import pytest

from candidate_feedback import start
from candidate_feedback.cli import main
from candidate_feedback.settings import Settings

TOKEN = "fictional-token-" * 3


def test_start_requires_tracker(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "start"])
    monkeypatch.setattr(start, "Settings", lambda: Settings(_env_file=None, spreadsheet_id=""))
    assert main() == 1


@pytest.fixture
def services(monkeypatch):
    pytest.importorskip("fastapi")
    from candidate_feedback.google_workspace import auth

    vault = Mock()
    vault.get_password.return_value = TOKEN
    monkeypatch.setattr(auth, "credential_store", lambda: vault)
    sheet = Mock()
    sheet.call_tool = AsyncMock(return_value=Mock(isError=False))
    monkeypatch.setattr(start.mcp, "access_token", lambda: "test")
    monkeypatch.setattr(start.mcp, "connect", lambda *_: nullcontext(sheet))
    return sheet


def test_address_rotation_and_shutdown(services, monkeypatch):
    old = start._record("https://old.trycloudflare.com/webhooks/rejection", TOKEN)
    new = start._record("https://new.trycloudflare.com/webhooks/rejection", TOKEN)
    assert new != old and TOKEN not in new
    read = AsyncMock(side_effect=[[[old]], [[new]], [[new]], [[new]], [[start.OFFLINE]]])
    monkeypatch.setattr(start, "_read_values", read)
    asyncio.run(start._publish("id", new, TOKEN))
    asyncio.run(start._publish("id", old, TOKEN, stop=True))
    asyncio.run(start._publish("id", new, TOKEN, stop=True))
    writes = [c.args[1] for c in services.call_tool.await_args_list]
    assert writes == [
        {"range": "Applications!J1", "spreadsheetId": "id", "values": [[v]]}
        for v in (new, start.OFFLINE)
    ]


def test_refuse_unrelated_cell(services, monkeypatch):
    monkeypatch.setattr(start, "_read_values", AsyncMock(return_value=[["unrelated"]]))
    with pytest.raises(RuntimeError, match="J1"):
        asyncio.run(start._publish("id", "new", TOKEN))
    services.call_tool.assert_not_awaited()


def test_interrupt_cleans_up(services, monkeypatch):
    monkeypatch.setattr(
        start,
        "Settings",
        lambda: Settings(_env_file=None, spreadsheet_id="test", live_langfuse=False),
    )
    monkeypatch.setattr(start, "_check", lambda _: "test")
    monkeypatch.setattr(start, "_server", lambda: nullcontext((Mock(), "test")))
    tunnel = Mock()
    tunnel.poll.side_effect = KeyboardInterrupt
    monkeypatch.setattr(
        start,
        "_tunnel",
        lambda *_: nullcontext((tunnel, "https://one.trycloudflare.com/webhooks/rejection")),
    )
    publish = AsyncMock()
    monkeypatch.setattr(start, "_publish", publish)
    assert start.start() == 0
    assert publish.await_count == 2
    assert publish.await_args.kwargs == {"stop": True}
