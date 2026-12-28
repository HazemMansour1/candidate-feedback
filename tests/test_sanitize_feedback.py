from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.experiments.samples import load_applications
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.schemas import SanitizedFeedback
from candidate_feedback.workflow.graph import FeedbackGraph

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def tracker():
    return InMemoryTracker(load_applications(EXAMPLES / "applications.json"))


def test_graph_persists_only_writer_feedback(tmp_path, tracker, provider):
    provider.sanitize.return_value = SanitizedFeedback(
        safe_strengths=["Found a duplicate join key and corrected the totals."],
        safe_growth_areas=[],
        flagged_notes_removed=["Too quiet for our team."],
    )
    change = tracker.set_decision("A08", "Rejected")
    database = str(tmp_path / "feedback.sqlite")
    with SqliteSaver.from_conn_string(database) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        result = graph.run(change.model_dump(), thread_id="test:A08")
        assert result["feedback"] == {
            "strengths": ["Found a duplicate join key and corrected the totals."],
            "growth_areas": [],
        }
        for checkpoint in saver.list(None):
            for private in ("Too quiet", "omar@example.com", "flagged_notes_removed"):
                assert private not in repr(checkpoint)

    with SqliteSaver.from_conn_string(database) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        assert graph.snapshot("test:A08").values == result


def test_repeated_rejection_skips_sanitization_and_old_feedback(tmp_path, tracker, provider):
    with SqliteSaver.from_conn_string(str(tmp_path / "repeat.sqlite")) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        first = tracker.set_decision("A02", "Rejected")
        result = graph.run(first.model_dump(), thread_id="test:A02")
        assert len(result["feedback"]["strengths"]) == 2
        repeated = tracker.set_decision("A02", "Rejected")
        skipped = graph.run(repeated.model_dump(), thread_id="test:A02")
        assert skipped["outcome"] == "skip"
        provider.sanitize.assert_called_once_with(
            interview_notes=tracker.get_application("A02").interview_notes
        )
        assert not skipped.get("feedback")


@pytest.mark.parametrize("app_id", ["A04", "A05"])
def test_unsafe_or_missing_notes_yield_empty_feedback(app_id, tracker, provider):
    graph = FeedbackGraph(tracker=tracker, provider=provider)
    provider.sanitize.return_value = SanitizedFeedback(
        safe_strengths=[], safe_growth_areas=[], flagged_notes_removed=["Awful fit."]
    )
    event = tracker.set_decision(app_id, "Rejected")
    state = graph.run(event.model_dump(), thread_id=f"test:{app_id}")
    assert state["feedback"] == {"strengths": [], "growth_areas": []}
    if app_id == "A05":
        provider.sanitize.assert_not_called()
    else:
        provider.sanitize.assert_called_once_with(
            interview_notes=tracker.get_application("A04").interview_notes
        )


def test_reversed_decision_stops_before_sanitization(tracker, provider):
    event = tracker.set_decision("A03", "Rejected")
    tracker.set_decision("A03", "Interviewing")
    state = FeedbackGraph(tracker=tracker, provider=provider).run(
        event.model_dump(), thread_id="test:A03"
    )
    assert state["outcome"] == "skip"
    assert "feedback" not in state
    provider.sanitize.assert_not_called()


def test_invalid_extraction_does_not_leak_into_checkpoints(tmp_path, tracker, provider):
    def invalid(**kwargs):
        return SanitizedFeedback(
            safe_strengths=["private remark"],
            safe_growth_areas=[],
            flagged_notes_removed=["private remark"],
        )

    provider.sanitize.side_effect = invalid
    event = tracker.set_decision("A08", "Rejected")
    with SqliteSaver.from_conn_string(str(tmp_path / "invalid.sqlite")) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        with pytest.raises(ValidationError):
            graph.run(event.model_dump(), thread_id="test:A08")
        assert "private remark" not in repr(list(saver.list(None)))
