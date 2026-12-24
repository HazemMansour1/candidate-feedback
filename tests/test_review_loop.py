from pathlib import Path
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from candidate_feedback.demo import load_applications
from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.trackers.memory import InMemoryTracker

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
REJECT = EmailEvaluation(approved=False, revision_instructions=["Private reviewer comment"])
APPROVE = EmailEvaluation(approved=True, revision_instructions=[])


@pytest.mark.parametrize("reviews", [[REJECT, APPROVE], [REJECT, REJECT, APPROVE], [REJECT] * 3])
def test_only_save_after_fresh_approval(tmp_path, reviews):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))
    provider.evaluate_email.side_effect = reviews
    drafts = Mock(wraps=LocalDraftStore(tmp_path))

    def revise(*, draft, evaluation, **kwargs):
        assert evaluation == REJECT
        drafts.save.assert_not_called()
        return draft.model_copy(update={"email_body": draft.email_body + " revised"})

    provider.revise_email.side_effect = revise
    with SqliteSaver.from_conn_string(":memory:") as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider, drafts=drafts)
        result = graph.run(change.model_dump(), thread_id="demo:A02")
        checkpoints = repr(list(saver.list(None)))
        assert "Private reviewer comment" not in checkpoints
        assert "Hi Mina," not in checkpoints

    assert provider.evaluate_email.call_count == len(reviews)
    assert provider.revise_email.call_count == result["revisions"] == len(reviews) - 1
    status = tracker.get_application("A02").feedback_status
    if reviews[-1].approved:
        reviewed = provider.evaluate_email.call_args.kwargs["draft"]
        assert reviewed.email_body.endswith(" revised" * result["revisions"])
        drafts.save.assert_called_once_with("A02", reviewed)
        assert status == "Draft created"
    else:
        assert result["outcome"] == "skip" and "receipt" not in result
        drafts.save.assert_not_called()
        assert status == "Not started"


@pytest.mark.parametrize("operation", ["evaluate_email", "revise_email"])
def test_model_failure_leaves_tracker_untouched(tmp_path, operation):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))
    provider.evaluate_email.return_value = REJECT
    getattr(provider, operation).side_effect = RuntimeError("Model unavailable")
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    with pytest.raises(RuntimeError, match="Model unavailable"):
        graph.run(change.model_dump(), thread_id="demo:A02")
    assert tracker.get_application("A02").feedback_status == "Not started"
    assert not list(tmp_path.iterdir())


def test_changed_application_stops_revision(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))

    def review(**kwargs):
        tracker.set_decision("A02", "Interviewing")
        return REJECT

    provider.evaluate_email.side_effect = review
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    result = graph.run(change.model_dump(), thread_id="demo:A02")
    assert result["outcome"] == "skip"
    provider.revise_email.assert_not_called()
    assert not list(tmp_path.iterdir())
