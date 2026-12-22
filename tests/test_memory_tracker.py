from pathlib import Path

import pytest
from pydantic import ValidationError

from candidate_feedback.demo import load_applications
from candidate_feedback.nodes import check_application
from candidate_feedback.trackers.memory import InMemoryTracker

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "applications.json"


def test_rejecting_twice_only_triggers_once():
    tracker = InMemoryTracker(load_applications(EXAMPLE))
    first = tracker.set_decision("A02", "Rejected")
    second = tracker.set_decision("A02", "Rejected")

    assert first.previous_decision == "Interviewing"
    assert second.previous_decision == "Rejected"
    assert check_application({"change": first.model_dump()})["outcome"] == "eligible"
    assert check_application({"change": second.model_dump()})["outcome"] == "skip"
    assert tracker.get_application("A02").decision == "Rejected"
    assert tracker.get_application("A03").decision == "Interviewing"


def test_tracker_keeps_private_fields_out_of_the_change_event():
    tracker = InMemoryTracker(load_applications(EXAMPLE))
    change = tracker.set_decision("A08", "Rejected")
    row = tracker.get_application("A08")
    assert row.email == "omar@example.com"
    assert row.interview_notes
    assert change.model_dump() == {
        "application_id": "A08",
        "previous_decision": "Interviewing",
        "decision": "Rejected",
        "feedback_status": "Not started",
        "has_draft": False,
    }


def test_tracker_edits_are_isolated_from_input_and_returned_rows():
    rows = load_applications(EXAMPLE)
    tracker = InMemoryTracker(rows)
    tracker.set_decision("A02", "Rejected")
    snapshot = tracker.get_application("A02")
    snapshot.decision = "Hired"
    assert tracker.get_application("A02").decision == "Rejected"
    assert rows["A02"].decision == "Interviewing"


def test_invalid_edits_leave_the_tracker_unchanged():
    tracker = InMemoryTracker(load_applications(EXAMPLE))
    with pytest.raises(ValueError, match="Unknown application ID"):
        tracker.set_decision("missing", "Rejected")
    with pytest.raises(ValidationError):
        tracker.set_decision("A02", "Reject")
    assert tracker.get_application("A02").decision == "Interviewing"


def test_mismatched_application_id_is_rejected():
    rows = load_applications(EXAMPLE)
    with pytest.raises(ValueError, match="application ID"):
        InMemoryTracker({"A02": rows["A03"]})
