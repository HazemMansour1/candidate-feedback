from pathlib import Path
from unittest.mock import Mock, call

import pytest

from candidate_feedback.experiments.samples import load_applications
from candidate_feedback.local.drafts import LocalDraftStore
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.observability.tracing import WorkflowTrace, local_tracing
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.workflow.graph import FeedbackGraph

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_default_needs_no_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with local_tracing(False) as client:
        assert client is None


def test_detailed_traces_mask_identifiers(tmp_path, provider):
    client = Mock()
    provider.sanitize.return_value.flagged_notes_removed = ["Too quiet"]
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    for app_id in ("A08", "A01"):
        change = tracker.set_decision(app_id, "Rejected")
        graph.run(
            change.model_dump(),
            thread_id=app_id,
            observer=WorkflowTrace(client, trace_content=True),
        )
    root = client.start_observation.return_value
    node = root.start_observation.return_value
    node.update.assert_any_call(
        input={
            "previous_decision": "Interviewing",
            "decision": "Rejected",
            "feedback_status": "Not started",
            "has_draft": False,
        }
    )
    node.update.assert_any_call(output={"outcome": "skip", "reason": "No new rejection"})
    node.update.assert_any_call(output={"draft_saved": True})
    node.update.assert_any_call(input={"feedback_status": "Not started", "draft_saved": True})
    node.update.assert_any_call(
        output={"tracker_updated": True, "feedback_status": "Draft created"}
    )
    node.start_observation.assert_not_called()
    exported = repr(client.mock_calls)
    for text in ("flagged_notes_removed", "Too quiet", "Hi [Candidate]", "interview_notes"):
        assert text in exported
    for private in ("A02", "A08", "Mina", "Omar", "@example.com", "draft_id"):
        assert private not in exported


def test_revision_content_is_separate_from_the_final_draft(tmp_path, provider):
    rows = load_applications(EXAMPLES / "applications.json")
    rows["A02"].interview_notes = "Mina A02 mina@example.com wrote tests."
    tracker = InMemoryTracker(rows)
    provider.evaluate_email.side_effect = [
        EmailEvaluation(approved=False, revision_instructions=["Edit Mina's feedback."]),
        EmailEvaluation(approved=True, revision_instructions=[]),
    ]
    provider.revise_email.side_effect = lambda draft, **kw: draft.model_copy(
        update={"email_body": "Revised for Mina."}
    )
    client = Mock()
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    event = tracker.set_decision("A02", "Rejected")
    graph.run(
        event.model_dump(), thread_id="private", observer=WorkflowTrace(client, trace_content=True)
    )
    root = client.start_observation.return_value
    exported = repr(client.mock_calls)
    assert "Edit [Candidate]" in exported
    assert "Hi [Candidate]" in exported
    assert "Revised for [Candidate]." in repr(root.update.call_args_list)
    assert "[Email] wrote tests." in exported
    for private in ("Mina", "A02", "@example.com", "private"):
        assert private not in exported


def test_standard_traces_only_show_steps_and_outcomes(tmp_path, provider):
    client = Mock()
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    for app_id in ("A02", "A01"):
        change = tracker.set_decision(app_id, "Rejected")
        graph.run(
            change.model_dump(), thread_id=app_id, observer=WorkflowTrace(client, mode="test")
        )
    assert client.start_observation.call_args_list == [call(name="candidate-feedback")] * 2
    root = client.start_observation.return_value
    assert root.end.call_count == 2
    scores = [item.kwargs for item in root.score_trace.call_args_list]
    assert {s["name"]: s["value"] for s in scores} == {
        "workflow_completed": 1,
        "first_pass_approved": 1,
        "revision_count": 0,
        "neutral_fallback": 0,
    }
    assert all(s["metadata"] == {"mode": "test"} for s in scores)
    root.start_observation.return_value.score_trace.assert_not_called()
    root.update.assert_any_call(metadata={"outcome": "skip"})
    root.update.assert_any_call(metadata={"outcome": "draft_saved", "revisions": 0})
    assert root.start_observation.call_count == root.start_observation.return_value.end.call_count
    for private in ("A02", "Mina", "interview_notes", "strengths", "draft_id", "email_body"):
        assert private not in repr(client.mock_calls)


def test_review_loop_and_failure_never_export_private_text(tmp_path, provider):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    provider.evaluate_email.return_value = EmailEvaluation(
        approved=False, revision_instructions=["private instructions"]
    )
    provider.revise_email.side_effect = lambda **kwargs: kwargs["draft"]
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    client = Mock()
    event = tracker.set_decision("A02", "Rejected")
    graph.run(event.model_dump(), thread_id="private", observer=WorkflowTrace(client))
    root = client.start_observation.return_value
    assert root.start_observation.call_args_list.count(call(name="evaluate_email")) == 1
    assert root.start_observation.call_args_list.count(call(name="revise_email")) == 1
    root.update.assert_called_once_with(metadata={"outcome": "neutral_fallback", "revisions": 1})
    assert {c.kwargs["name"]: c.kwargs["value"] for c in root.score_trace.call_args_list} == {
        "workflow_completed": 1,
        "first_pass_approved": 0,
        "revision_count": 1,
        "revision_success": 0,
        "neutral_fallback": 1,
    }
    root.score_trace.reset_mock()

    provider.sanitize.side_effect = RuntimeError("private error")
    event = tracker.set_decision("A03", "Rejected")
    with pytest.raises(RuntimeError, match="private error"):
        graph.run(event.model_dump(), thread_id="private", observer=WorkflowTrace(client))
    root.update.assert_called_with(level="ERROR")
    root.score_trace.assert_called_once_with(
        name="workflow_completed", value=0, data_type="BOOLEAN", metadata=None
    )
    root.start_observation.return_value.update.assert_called_with(level="ERROR")
    assert "private" not in repr(client.mock_calls)
