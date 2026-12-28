from pathlib import Path

import pytest
from pydantic import ValidationError

from candidate_feedback.experiments.samples import load_applications
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.schemas import DraftReceipt
from candidate_feedback.workflow.nodes import check_application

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


def test_repeating_the_same_receipt_is_safe_but_a_different_one_cannot_overwrite_it():
    tracker = InMemoryTracker(load_applications(EXAMPLE))
    tracker.set_decision("A02", "Rejected")
    receipt = DraftReceipt(draft_id="local-A02")
    tracker.record_draft("A02", receipt)
    tracker.record_draft("A02", receipt)
    with pytest.raises(RuntimeError, match="Tracker left unchanged"):
        tracker.record_draft("A02", DraftReceipt(draft_id="another-draft"))
    assert tracker.get_application("A02").existing_draft_ref == "local-A02"


@pytest.mark.parametrize("app_id", ["A01", "A06", "A07"])
def test_late_receipt_cannot_overwrite_an_ineligible_row(app_id):
    tracker = InMemoryTracker(load_applications(EXAMPLE))
    before = tracker.get_application(app_id)
    with pytest.raises(RuntimeError, match="Tracker left unchanged"):
        tracker.record_draft(app_id, DraftReceipt(draft_id="late-draft"))
    assert tracker.get_application(app_id) == before
