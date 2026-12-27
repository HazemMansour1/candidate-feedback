"""Discovery tests never open a Google connection."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from candidate_feedback.google_workspace import mcp as mcp


def test_discovery(monkeypatch, capsys):
    monkeypatch.setattr(mcp, "access_token", lambda: "test-token")
    listing = AsyncMock(side_effect=[["get_draft"], ["update_values"]])
    monkeypatch.setattr(mcp, "list_tools", listing)
    asyncio.run(mcp.discover())
    output = capsys.readouterr().out
    assert [call.args[0] for call in listing.await_args_list] == list(mcp.SERVERS.values())
    assert "get_draft" in output and "update_values" in output
    assert "test-token" not in output


def test_one_failure_still_checks_other_service(monkeypatch, capsys):
    monkeypatch.setattr(mcp, "access_token", lambda: "test-token")
    failure = ExceptionGroup("details", [RuntimeError("test-token")])
    monkeypatch.setattr(mcp, "list_tools", AsyncMock(side_effect=[failure, ["get_values"]]))
    with pytest.raises(RuntimeError, match="Gmail") as error:
        asyncio.run(mcp.discover())
    output = capsys.readouterr().out
    assert "get_values" in output
    assert "test-token" not in output + str(error.value)


def test_reject_unconfigured_destination():
    async def connect():
        async with mcp.connect("https://untrusted.invalid", "test-token"):
            pytest.fail("Unconfigured server reached")

    with pytest.raises(ValueError, match="configured Google"):
        asyncio.run(connect())
