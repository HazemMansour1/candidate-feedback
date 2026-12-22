from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.schemas import DecisionChange

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_event(filename: str) -> dict[str, object]:
    return DecisionChange.model_validate_json((EXAMPLES / filename).read_bytes()).model_dump()


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "eligible"),
        ({"previous_decision": None}, "eligible"),
        ({"previous_decision": "Rejected"}, "skip"),
        ({"decision": "Interviewing"}, "skip"),
        ({"decision": "Hired"}, "skip"),
        ({"decision": "Withdrawn"}, "skip"),
        ({"has_draft": True}, "skip"),
        ({"feedback_status": "Processing"}, "skip"),
        ({"feedback_status": "Draft created"}, "skip"),
        ({"feedback_status": "Review draft"}, "skip"),
        ({"feedback_status": "Sent"}, "skip"),
        ({"feedback_status": "Check Gmail"}, "skip"),
        ({"feedback_status": "On hold"}, "skip"),
        ({"feedback_status": "Needs access"}, "skip"),
    ],
)
def test_eligibility(changes, expected):
    change = load_event("rejected.json") | changes
    assert FeedbackGraph().run(change, thread_id="test")["outcome"] == expected


@pytest.mark.parametrize(
    "invalid",
    [
        {"decision": "reject"},
        {"application_id": "  "},
        {"has_draft": "false"},
        {"feedback_status": "unknown"},
        {"interview_notes": "This should stay outside checkpoint data."},
        {"email": "demo@example.com"},
    ],
)
def test_malformed_or_private_fields_rejected(invalid):
    with pytest.raises(ValidationError):
        DecisionChange.model_validate(load_event("rejected.json") | invalid)


def test_reopen_sqlite_and_keep_applications_separate(tmp_path):
    database = str(tmp_path / "threads.sqlite")
    with SqliteSaver.from_conn_string(database) as saver:
        graph = FeedbackGraph(saver)
        graph.run(load_event("already-drafted.json"), thread_id="demo:A01")
        graph.run(load_event("rejected.json"), thread_id="demo:A02")
    with SqliteSaver.from_conn_string(database) as saver:
        restored = FeedbackGraph(saver)
        state_a = restored.snapshot("demo:A01")
        state_b = restored.snapshot("demo:A02")
        assert state_a.values["outcome"] == "skip"
        assert state_a.values["change"]["application_id"] == "A01"
        assert state_b.values["outcome"] == "eligible"
        assert state_b.values["change"]["application_id"] == "A02"
        assert state_a.next == state_b.next == ()


def test_private_notes_rejected_before_first_checkpoint(tmp_path):
    with SqliteSaver.from_conn_string(str(tmp_path / "private.sqlite")) as saver:
        graph = FeedbackGraph(saver)
        change = load_event("rejected.json") | {"interview_notes": "sensitive example"}
        with pytest.raises(ValidationError):
            graph.run(change, thread_id="demo:A02")
        assert not list(saver.list(None))
