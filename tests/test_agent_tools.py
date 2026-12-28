"""Exercise the agent boundary without touching Google."""

import asyncio
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage

from candidate_feedback.google_workspace import operations as google
from candidate_feedback.google_workspace.agent import agent_model, run_agent
from candidate_feedback.google_workspace.tools import DraftContext, build_agent_tools
from candidate_feedback.schemas import Application, DraftReceipt, EmailDraft


@pytest.fixture
def run(monkeypatch):
    app = Application(
        source="sheets",
        tracker_id="sheet",
        application_id="A01",
        first_name="Sam",
        email="sam@example.com",
        position="Analyst",
        decision="Rejected",
        interview_notes="Private notes",
        feedback_status="Not started",
    )
    ctx = DraftContext(app, 2, EmailDraft(email_subject="Update", email_body="Hi Sam"))
    for name, result in {
        "read_application": app,
        "check_existing_draft": None,
        "create_draft": DraftReceipt(draft_id="private"),
        "verify_draft": DraftReceipt(
            draft_id="private", view_url="https://mail.google.com/mail/#drafts?compose=example"
        ),
        "mark_created": None,
    }.items():
        monkeypatch.setattr(google, name, AsyncMock(return_value=result))
    tools = {t.name: t for t in build_agent_tools(ctx, "sheets", "gmail")}
    return ctx, tools


def test_restricted_inputs_and_outputs(run):
    _, tools = run
    assert set(tools) == {
        "check_application_status",
        "check_existing_draft",
        "create_gmail_draft",
        "mark_draft_created",
    }
    for tool in tools.values():
        assert tool.args == {}
        with pytest.raises(TypeError):
            asyncio.run(tool.ainvoke({"to": "other@example.com", "row": 5}))
    google.create_draft.assert_not_awaited()
    assert asyncio.run(tools["check_application_status"].ainvoke({})) == {
        "decision": "Rejected",
        "feedback_status": "Not started",
        "eligible": True,
    }
    google.check_existing_draft.return_value = "private"
    assert asyncio.run(tools["check_existing_draft"].ainvoke({})) == {"draft_registered": True}


def test_verified_before_update_and_no_duplicates(run):
    ctx, tools = run
    create = tools["create_gmail_draft"]
    mark = tools["mark_draft_created"]
    assert asyncio.run(mark.ainvoke({})) == "ready"
    google.mark_created.assert_not_awaited()

    async def twice(tool):
        await asyncio.gather(tool.ainvoke({}), tool.ainvoke({}))

    asyncio.run(twice(create))
    assert ctx.status == "verified"
    google.create_draft.assert_awaited_once_with("sheets", "gmail", ctx.application, ctx.draft)
    google.verify_draft.assert_awaited_once_with(
        "gmail", ctx.application, ctx.draft, google.create_draft.return_value
    )
    assert ctx.receipt == google.verify_draft.return_value
    asyncio.run(twice(mark))
    google.mark_created.assert_awaited_once_with("sheets", 2, ctx.application, ctx.receipt)
    assert asyncio.run(create.ainvoke({})) == "completed"
    assert google.create_draft.await_count == 1


@pytest.mark.parametrize("operation", ["create_draft", "verify_draft", "mark_created"])
def test_uncertain_write_requires_review(run, operation):
    _, tools = run
    getattr(google, operation).side_effect = TimeoutError("private details")
    asyncio.run(tools["create_gmail_draft"].ainvoke({}))
    assert asyncio.run(tools["mark_draft_created"].ainvoke({})) == "needs_review"
    assert asyncio.run(tools["create_gmail_draft"].ainvoke({})) == "needs_review"
    assert asyncio.run(tools["mark_draft_created"].ainvoke({})) == "needs_review"
    assert google.create_draft.await_count == 1
    assert google.mark_created.await_count == int(operation == "mark_created")


def test_moved_row_blocks_creation(run):
    ctx, tools = run
    google.read_application.return_value = ctx.application.model_copy(
        update={"application_id": "B02"}
    )
    assert not asyncio.run(tools["check_application_status"].ainvoke({}))["eligible"]
    assert asyncio.run(tools["create_gmail_draft"].ainvoke({})) == "needs_review"
    google.create_draft.assert_not_awaited()


def simulate(ctx, *turns, model=None):
    model = model or Mock()
    model.bind_tools.return_value.ainvoke = AsyncMock(
        side_effect=[
            AIMessage(
                content="done",
                tool_calls=[
                    {"name": name, "args": {}, "id": f"{i}-{j}"} for j, name in enumerate(turn)
                ],
            )
            for i, turn in enumerate(turns)
        ]
    )
    return asyncio.run(run_agent(ctx, "sheets", "gmail", model=model))


CHECK = "check_application_status"
LOOKUP = "check_existing_draft"
CREATE = "create_gmail_draft"
MARK = "mark_draft_created"


def test_agent_completes_only_after_registration(run):
    ctx, _ = run
    model = Mock()
    assert simulate(ctx, [CHECK], [LOOKUP], [CREATE], [MARK], model=model) == (
        "completed",
        [CHECK, LOOKUP, CREATE, MARK],
    )
    turns = model.bind_tools.return_value.ainvoke.await_args_list
    for turn, name in zip(turns, [CHECK, LOOKUP, CREATE, MARK], strict=True):
        assert turn.args[0][-1].content.startswith(f"Call {name} now")
    google.mark_created.assert_awaited_once()


@pytest.mark.parametrize("turn", [[], [LOOKUP], [CREATE], [MARK], ["send_email"], [CHECK, LOOKUP]])
def test_agent_rejects_unsupported_or_premature_actions(run, turn):
    ctx, _ = run
    assert simulate(ctx, turn) == ("needs_review", [])
    google.create_draft.assert_not_awaited()
    google.mark_created.assert_not_awaited()


def test_agent_skips_existing_draft(run):
    ctx, _ = run
    google.check_existing_draft.return_value = "existing"
    assert simulate(ctx, [CHECK], [LOOKUP]) == ("skipped", [CHECK, LOOKUP])
    google.create_draft.assert_not_awaited()


def test_agent_stops_before_repeating_a_successful_call(run):
    ctx, _ = run
    assert simulate(ctx, [CHECK], [CHECK]) == ("needs_review", [CHECK])
    google.read_application.assert_awaited_once()


def test_agent_stops_on_uncertain_creation(run):
    ctx, _ = run
    google.verify_draft.side_effect = TimeoutError()
    assert simulate(ctx, [CHECK], [LOOKUP], [CREATE]) == ("needs_review", [CHECK, LOOKUP, CREATE])
    google.mark_created.assert_not_awaited()


def test_agent_lookup_failure_is_not_a_skip(run):
    ctx, _ = run
    google.check_existing_draft.side_effect = TimeoutError()
    assert simulate(ctx, [CHECK], [LOOKUP]) == ("needs_review", [CHECK, LOOKUP])
    google.create_draft.assert_not_awaited()


@pytest.mark.parametrize("invalid", [False, True])
def test_gemini_agent_uses_same_tool_guards(run, monkeypatch, tmp_path, invalid):
    from candidate_feedback.providers import gemini

    ctx, _ = run
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FEEDBACK_AGENT_PROVIDER", raising=False)
    monkeypatch.setenv("FEEDBACK_PROVIDER", "gemini")
    monkeypatch.setitem(sys.modules, "langchain_ollama", None)
    monkeypatch.setitem(sys.modules, "ollama", None)
    sequence = [CHECK, LOOKUP, CREATE, MARK]
    requests = []

    def request(settings, body):
        assert "Private notes" not in str(body)
        assert "sam@example.com" not in str(body)
        assert "Hi Sam" not in str(body)
        assert [d["name"] for d in body["tools"][0]["functionDeclarations"]] == sequence
        if requests:
            assert body["contents"][-2]["parts"][0]["thoughtSignature"] == "signed"
            assert body["contents"][-1]["parts"][0]["functionResponse"]["id"] == str(len(requests))
        name = CREATE if invalid else sequence[len(requests)]
        requests.append(body)
        return [
            {
                "functionCall": {"name": name, "id": str(len(requests)), "args": {}},
                "thoughtSignature": "signed",
            }
        ], {}

    monkeypatch.setattr(gemini, "_request", request)
    outcome, calls = asyncio.run(run_agent(ctx, "sheets", "gmail"))
    if invalid:
        assert (outcome, calls) == ("needs_review", [])
        google.create_draft.assert_not_awaited()
    else:
        assert (outcome, calls) == ("completed", sequence)
        google.create_draft.assert_awaited_once()
        google.mark_created.assert_awaited_once()


def test_missing_qwen_agent_dependency(monkeypatch):
    monkeypatch.setenv("FEEDBACK_AGENT_PROVIDER", "qwen")
    monkeypatch.setitem(sys.modules, "langchain_ollama", None)
    with pytest.raises(RuntimeError, match="--extra integrations"):
        agent_model()


def test_qwen_agent_uses_local_client_only():
    pytest.importorskip("langchain_ollama")
    model = agent_model()
    assert model.base_url == "http://127.0.0.1:11434/"
    assert model.client_kwargs == {"trust_env": False, "follow_redirects": False}
