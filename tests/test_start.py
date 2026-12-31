"""Exercise startup and shutdown without opening a tunnel or editing Sheets."""

import asyncio
import socket
import sys
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

import httpx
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


@pytest.fixture
def tunnels(monkeypatch):
    # Exercise the real startup and cleanup logic without waiting or opening a tunnel.
    clock = Mock()
    clock.monotonic.return_value = 0

    def advance(seconds):
        clock.monotonic.return_value += seconds

    clock.sleep.side_effect = advance
    monkeypatch.setattr(start, "time", clock)
    process = Mock()
    process.poll.return_value = None
    process.stdout = ["https://test.trycloudflare.com "]
    launch = Mock(return_value=nullcontext(process))
    monkeypatch.setattr(start.subprocess, "Popen", launch)
    get = Mock()
    monkeypatch.setattr(start.httpx, "get", get)
    yield get, clock
    launch.assert_called_once()
    process.terminate.assert_called_once()


def dns_failure():
    error = httpx.ConnectError("lookup failed")
    error.__cause__ = socket.gaierror(11001, "getaddrinfo failed")
    return error


def test_dns_recovers_on_same_tunnel(tunnels, capsys):
    get, clock = tunnels
    checks = []

    def check(url, **kwargs):
        assert url == "https://test.trycloudflare.com/health"
        checks.append(clock.monotonic())
        if checks[-1] < 210:
            raise dns_failure()
        return httpx.Response(200, json={"instance": "ok"})

    get.side_effect = check
    with start._tunnel("cloudflared", "ok") as (_, url):
        assert url == "https://test.trycloudflare.com/webhooks/rejection"
    assert checks == list(range(0, 211, 10))
    output = capsys.readouterr().out
    assert "Waiting for Cloudflare DNS" in output
    assert "03:20" in output


def test_slow_probe_counts_toward_retry_interval(tunnels):
    get, clock = tunnels

    def check(url, **kwargs):
        if get.call_count == 1:
            clock.sleep(5)
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"instance": "ok"})

    get.side_effect = check
    with start._tunnel("cloudflared", "ok"):
        assert clock.monotonic() == 10


def test_dns_timeout_suggests_polling(tunnels):
    get, clock = tunnels
    get.side_effect = dns_failure()
    with pytest.raises(RuntimeError) as error, start._tunnel("cloudflared", "ok"):
        pytest.fail("An unresolved route was accepted")
    assert "DNS" in str(error.value)
    assert "start --poll" in str(error.value)
    assert clock.monotonic() == 900
    assert get.call_count == 90


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.ConnectError("offline"), "could not connect"),
        (httpx.ReadTimeout("slow"), "request timed out"),
        (httpx.Response(502), "HTTP 502"),
        (httpx.Response(200, text="invalid"), "invalid JSON"),
        (httpx.Response(200, json={"instance": "other"}), "did not match"),
    ],
)
def test_unverified_route_never_published(tunnels, response, reason):
    get, _ = tunnels
    if isinstance(response, Exception):
        get.side_effect = response
    else:
        get.return_value = response
    with pytest.raises(RuntimeError, match=reason), start._tunnel("cloudflared", "ok"):
        pytest.fail("An unverified route was accepted")


def test_tunnel_exit_before_url():
    process = Mock()
    process.poll.return_value = 1
    with pytest.raises(RuntimeError, match="exited.*code 1"):
        start._wait_for_route(process, Mock(), "ok")


def test_cancel_during_dns_check(tunnels):
    get, _ = tunnels
    get.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt), start._tunnel("cloudflared", "ok"):
        pytest.fail("Startup was cancelled")


def test_poll_command(services, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "start", "--poll"])
    monkeypatch.setattr(start, "Settings", lambda: Mock(spreadsheet_id="id", live_langfuse=False))
    monkeypatch.setattr(start, "_check", Mock())
    publish = AsyncMock()
    poll = AsyncMock()
    monkeypatch.setattr(start, "_publish", publish)
    monkeypatch.setattr(start, "_poll", poll)
    assert main() == 0
    publish.assert_awaited_once_with("id", start.OFFLINE, TOKEN)
    poll.assert_awaited_once_with("id")


def test_poll_transitions(services, monkeypatch):
    from candidate_feedback.google_workspace import workflow
    from candidate_feedback.google_workspace.operations import HEADERS

    monkeypatch.delenv("FEEDBACK_REVIEW_IDS", raising=False)
    run = AsyncMock()
    monkeypatch.setattr(workflow, "run_live", run)
    monkeypatch.setattr(start.asyncio, "sleep", AsyncMock())
    reads = []
    for decision in ["Interviewing", "Rejected", "Rejected", "Applied", "Rejected"]:
        rows = [HEADERS[:5], ["old", "", "", "", "Rejected"], ["one", "", "", "", decision]]
        if reads:
            rows.extend([["two", "", "", "", decision], ["new", "", "", "", "Rejected"]])
        if decision == "Interviewing":
            rows.append(["two", "", "", "", decision])
        reads.extend([[[start.OFFLINE]], rows])
    reads.extend([[["new webhook"]], rows])
    monkeypatch.setattr(start, "_read_values", AsyncMock(side_effect=reads))
    run.side_effect = [{"outcome": "completed"}, RuntimeError(), {"outcome": "skip"}]
    with pytest.raises(RuntimeError, match="webhook"):
        asyncio.run(start._poll("id"))
    assert [c.args[1] for c in run.await_args_list] == ["one", "two", "one"]
    assert run.await_args_list[0].kwargs == {"previous_decision": "Interviewing"}


def test_poll_duplicate_ids(services, monkeypatch):
    from candidate_feedback.google_workspace.operations import HEADERS

    rows = [HEADERS[:5], ["one"], ["one"]]
    monkeypatch.setattr(start, "_read_values", AsyncMock(side_effect=[[], rows]))
    with pytest.raises(RuntimeError, match="Duplicate"):
        asyncio.run(start._decisions("id"))


def test_composio_timeout_does_not_suggest_google_polling(tunnels):
    get, _ = tunnels
    get.side_effect = dns_failure()
    with (
        pytest.raises(RuntimeError) as error,
        start._tunnel("cloudflared", "ok", origin="http://127.0.0.1:8010"),
    ):
        pytest.fail("An unresolved route was accepted")
    assert "composio start" in str(error.value)
    assert "--poll" not in str(error.value)
