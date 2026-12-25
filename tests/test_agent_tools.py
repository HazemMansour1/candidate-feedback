"""Exercise the agent boundary without touching Google."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from candidate_feedback import google_workspace as google
from candidate_feedback.agent_tools import DraftContext, build_agent_tools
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
        "verify_draft": None,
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
    google.verify_draft.assert_awaited_once_with("gmail", ctx.application, ctx.draft, ctx.receipt)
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
