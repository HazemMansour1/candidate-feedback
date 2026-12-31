"""Test routing from a Sheets snapshot to the restricted draft agent."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from candidate_feedback.google_workspace import workflow as workflow
from candidate_feedback.schemas import Application, EmailDraft, EmailEvaluation, SanitizedFeedback


@pytest.fixture
def google(monkeypatch):
    app = Application(
        source="sheets",
        tracker_id="sheet",
        application_id="A006",
        first_name="Jamie",
        email="jamie@example.com",
        position="Analyst",
        decision="Rejected",
        interview_notes="Clear dashboard.",
        feedback_status="Not started",
    )
    monkeypatch.setattr(workflow, "find_application", AsyncMock(return_value=(7, app)))
    monkeypatch.setattr(
        workflow, "run_agent", AsyncMock(return_value=("completed", ["mark_draft_created"]))
    )
    provider = Mock()
    provider.sanitize.return_value = SanitizedFeedback(
        safe_strengths=["Clear dashboard."], safe_growth_areas=[], flagged_notes_removed=[]
    )
    provider.generate_email.return_value = EmailDraft(
        email_subject="Update", email_body="Hi Jamie, clear dashboard."
    )
    provider.evaluate_email.return_value = EmailEvaluation(approved=True, revision_instructions=[])
    return provider


def run(provider, previous=None):
    return asyncio.run(
        workflow.run_google(
            "sheets", "gmail", "sheet", "A006", provider, previous_decision=previous
        )
    )


@pytest.mark.parametrize(
    "status,expected",
    [("completed", "completed"), ("skipped", "skip"), ("needs_review", "needs_review")],
)
def test_approved(google, status, expected):
    workflow.run_agent.return_value = (status, ["check_application_status"])
    result = run(google)
    assert result["outcome"] == expected
    assert result["tool_calls"] == ["check_application_status"]
    draft, sheets, gmail = workflow.run_agent.await_args.args
    assert (draft.row, draft.draft, sheets, gmail) == (
        7,
        google.generate_email.return_value,
        "sheets",
        "gmail",
    )
    assert "Jamie" not in str(result)


def test_fallback(google):
    google.evaluate_email.return_value = EmailEvaluation(
        approved=False, revision_instructions=["Revise"]
    )
    google.revise_email.return_value = google.generate_email.return_value
    result = run(google)
    assert result["used_fallback"] and result["outcome"] == "completed"
    assert "dashboard" not in workflow.run_agent.await_args.args[0].draft.email_body


def test_no_new_rejection(google):
    assert run(google, "Rejected")["outcome"] == "skip"
    google.sanitize.assert_not_called()
    workflow.run_agent.assert_not_awaited()


def test_registered_draft_skips_before_generation(google):
    row, app = workflow.find_application.return_value
    workflow.find_application.return_value = (
        row,
        app.model_copy(update={"feedback_status": "Draft created", "existing_draft_ref": "r-test"}),
    )
    assert run(google)["outcome"] == "skip"
    google.sanitize.assert_not_called()
    workflow.run_agent.assert_not_awaited()


@pytest.mark.parametrize("domain", ["example.com", "example.org"])
@pytest.mark.parametrize("visible", [True, False])
def test_live_trace_content(google, domain, visible):
    row, app = workflow.find_application.return_value
    app.email = "jamie@" + domain
    app.interview_notes = f"Clear dashboard. Jamie A006 {app.email}"
    client = Mock()
    observer = workflow.WorkflowTrace(client, trace_content=visible)
    asyncio.run(workflow.run_google("sheets", "gmail", "sheet", "A006", google, observer=observer))
    exported = repr(client.mock_calls)
    assert ("Clear dashboard." in exported) == visible
    assert ("Hi [Candidate]" in exported) == visible
    assert ("mark_draft_created" in exported) == visible
    assert "Jamie" not in exported and "A006" not in exported and app.email not in exported
    assert observer.context is None


@pytest.mark.parametrize("visible", [True, False])
def test_nested_draft_tools(google, monkeypatch, visible):
    from langchain_core.messages import AIMessage

    from candidate_feedback.google_workspace import agent, operations
    from candidate_feedback.schemas import DraftReceipt

    names = [
        "check_application_status",
        "check_existing_draft",
        "create_gmail_draft",
        "mark_draft_created",
    ]
    model = Mock()
    model.bind_tools.return_value.ainvoke = AsyncMock(
        side_effect=[
            AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": name}])
            for name in names
        ]
    )
    monkeypatch.setattr(workflow, "run_agent", agent.run_agent)
    monkeypatch.setattr(agent, "agent_model", lambda: model)
    for method, result in {
        "read_application": workflow.find_application.return_value[1],
        "check_existing_draft": None,
        "create_draft": DraftReceipt(draft_id="private-id"),
        "verify_draft": DraftReceipt(
            draft_id="private-id", view_url="https://mail.google.com/mail/#drafts?compose=example"
        ),
        "mark_created": None,
    }.items():
        monkeypatch.setattr(operations, method, AsyncMock(return_value=result))
    client = Mock()
    root = client.start_observation.return_value
    parent = Mock()
    root.start_observation.side_effect = lambda name: parent if name == "draft_agent" else Mock()
    children = [Mock() for _ in names]
    parent.start_observation.side_effect = children
    observer = workflow.WorkflowTrace(client, trace_content=visible)
    result = asyncio.run(
        workflow.run_google("sheets", "gmail", "sheet", "A006", google, observer=observer)
    )
    assert result["outcome"] == "completed"
    assert [c.kwargs for c in parent.start_observation.call_args_list] == [
        {"name": name, "as_type": "tool"} for name in names
    ]
    for child in children:
        child.end.assert_called_once()
        assert child.update.called == visible
        assert "private-id" not in str(child.mock_calls)
    if visible:
        children[-1].update.assert_called_with(output="completed")


def test_uncertain_delivery_reports_failure_and_redacts_role(google):
    _, application = workflow.find_application.return_value
    application.position = "Analyst for Jamie A006 (jamie@example.com)"
    workflow.run_agent.return_value = ("needs_review", ["create_gmail_draft"])
    client = Mock()
    observer = workflow.WorkflowTrace(client, trace_content=True)
    asyncio.run(workflow.run_google("sheets", "gmail", "sheet", "A006", google, observer=observer))
    root = client.start_observation.return_value
    root.score_trace.assert_called_once_with(
        name="workflow_completed", value=0, data_type="BOOLEAN", metadata=None
    )
    assert "Analyst for [Candidate]" in repr(client.mock_calls)
    for private in ("Jamie", "A006", "jamie@example.com"):
        assert private not in repr(client.mock_calls)
