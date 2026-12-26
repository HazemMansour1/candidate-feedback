from pathlib import Path
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.experiments.demo import load_applications
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.workflow.graph import FeedbackGraph

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def tracker():
    return InMemoryTracker(load_applications(EXAMPLES / "applications.json"))


@pytest.fixture
def provider():
    return ReplayProvider(EXAMPLES / "feedback.json")


def test_graph_persists_only_writer_feedback(tmp_path, tracker, provider):
    change = tracker.set_decision("A08", "Rejected")
    database = str(tmp_path / "feedback.sqlite")
    with SqliteSaver.from_conn_string(database) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        result = graph.run(change.model_dump(), thread_id="demo:A08")
        assert result["feedback"] == {
            "strengths": [
                "We appreciated your ability to identify and correct a data accuracy issue."
            ],
            "growth_areas": [],
        }
        for checkpoint in saver.list(None):
            for private in ("Too quiet", "omar@example.com", "flagged_notes_removed"):
                assert private not in repr(checkpoint)

    with SqliteSaver.from_conn_string(database) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider)
        assert graph.snapshot("demo:A08").values == result


def test_repeated_rejection_skips_replay_and_old_feedback(tmp_path, tracker, provider):
    replay = Mock(wraps=provider)
    with SqliteSaver.from_conn_string(str(tmp_path / "repeat.sqlite")) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=replay)
        first = tracker.set_decision("A02", "Rejected")
        result = graph.run(first.model_dump(), thread_id="demo:A02")
        assert len(result["feedback"]["strengths"]) == 2
        repeated = tracker.set_decision("A02", "Rejected")
        skipped = graph.run(repeated.model_dump(), thread_id="demo:A02")
        assert skipped["outcome"] == "skip"
        replay.sanitize.assert_called_once_with(
            application_id="A02", interview_notes=tracker.get_application("A02").interview_notes
        )
        assert not skipped.get("feedback")


@pytest.mark.parametrize("app_id", ["A04", "A05"])
def test_unsafe_or_missing_notes_yield_empty_feedback(app_id, tracker, provider):
    replay = Mock(wraps=provider)
    graph = FeedbackGraph(tracker=tracker, provider=replay)
    event = tracker.set_decision(app_id, "Rejected")
    state = graph.run(event.model_dump(), thread_id=f"demo:{app_id}")
    assert state["feedback"] == {"strengths": [], "growth_areas": []}
    if app_id == "A05":
        replay.sanitize.assert_not_called()
    else:
        replay.sanitize.assert_called_once_with(
            application_id="A04", interview_notes=tracker.get_application("A04").interview_notes
        )


def test_reversed_decision_stops_before_replay(tracker):
    event = tracker.set_decision("A03", "Rejected")
    tracker.set_decision("A03", "Interviewing")
    provider = Mock(spec=ReplayProvider)
    state = FeedbackGraph(tracker=tracker, provider=provider).run(
        event.model_dump(), thread_id="demo:A03"
    )
    assert state["outcome"] == "skip"
    assert "feedback" not in state
    provider.sanitize.assert_not_called()


def test_missing_sample_stops_the_graph(tmp_path, tracker):
    path = tmp_path / "feedback.json"
    path.write_text("{}", encoding="utf-8")
    graph = FeedbackGraph(tracker=tracker, provider=ReplayProvider(path))
    event = tracker.set_decision("A02", "Rejected")
    with pytest.raises(ValueError, match="No feedback sample"):
        graph.run(event.model_dump(), thread_id="demo:A02")


def test_invalid_sample_does_not_leak_into_checkpoints(tmp_path, tracker):
    path = tmp_path / "feedback.json"
    path.write_text(
        '{"A08":{"feedback":{"safe_strengths":["private remark"],"safe_growth_areas":[],'
        '"flagged_notes_removed":["private remark"]}}}',
        encoding="utf-8",
    )
    event = tracker.set_decision("A08", "Rejected")
    with SqliteSaver.from_conn_string(str(tmp_path / "invalid.sqlite")) as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=ReplayProvider(path))
        with pytest.raises(ValidationError):
            graph.run(event.model_dump(), thread_id="demo:A08")
        assert "private remark" not in repr(list(saver.list(None)))
