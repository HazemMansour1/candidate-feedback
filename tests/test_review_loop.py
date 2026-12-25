from pathlib import Path
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END

from candidate_feedback.demo import load_applications
from candidate_feedback.drafting import compose_draft
from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.trackers.memory import InMemoryTracker

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
REJECT = EmailEvaluation(approved=False, revision_instructions=["Private reviewer comment"])
APPROVE = EmailEvaluation(approved=True, revision_instructions=[])


def test_compiled_graph_shows_distinct_review_routes(tmp_path):
    graph = FeedbackGraph(
        tracker=InMemoryTracker({}),
        provider=ReplayProvider(EXAMPLES / "feedback.json"),
        drafts=LocalDraftStore(tmp_path),
    )
    edges = graph._graph.get_graph().edges
    assert {(e.data, e.target) for e in edges if e.source == "evaluate_email"} == {
        ("approved", "save_draft"),
        ("revise", "revise_email"),
        ("fallback", "neutral_fallback"),
        ("skip", END),
    }
    assert {e.target for e in edges if e.source == "neutral_fallback"} == {"save_draft"}
    assert {e.target for e in edges if e.source == "revise_email"} == {
        "evaluate_email",
        "neutral_fallback",
        END,
    }


@pytest.mark.parametrize("reviews", [[REJECT, APPROVE], [REJECT, REJECT, APPROVE], [REJECT] * 3])
def test_save_approved_revision_or_neutral_fallback(tmp_path, reviews):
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
    assert tracker.get_application("A02").feedback_status == "Draft created"
    assert result["receipt"]["draft_id"] == "local-A02"
    if reviews[-1].approved:
        assert not result["used_fallback"]
        reviewed = provider.evaluate_email.call_args.kwargs["draft"]
        assert reviewed.email_body.endswith(" revised" * result["revisions"])
        drafts.save.assert_called_once_with("A02", reviewed)
    else:
        assert result["used_fallback"]
        neutral = compose_draft(
            first_name="Mina", position="QA Engineer", strengths=[], growth_areas=[]
        )
        assert "Hello Mina," in neutral.email_body
        assert "We're sorry we couldn't give you better news." in neutral.email_body
        assert "Private reviewer comment" not in neutral.email_body
        drafts.save.assert_called_once_with("A02", neutral)


def test_replayed_trigger_after_fallback_does_not_repeat_work(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    event = tracker.set_decision("A02", "Rejected").model_dump()
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))
    provider.evaluate_email.return_value = REJECT
    drafts = Mock(wraps=LocalDraftStore(tmp_path))
    with SqliteSaver.from_conn_string(":memory:") as saver:
        graph = FeedbackGraph(saver, tracker=tracker, provider=provider, drafts=drafts)
        first = graph.run(event, thread_id="demo:A02")
        assert first["used_fallback"] and first["revisions"] == 1
        repeat = graph.run(event, thread_id="demo:A02")
        assert repeat["outcome"] == "skip"
        assert not repeat["receipt"] and not repeat["feedback"]
        assert not repeat["used_fallback"] and repeat["revisions"] == 0
    provider.sanitize.assert_called_once()
    provider.generate_email.assert_called_once()
    provider.evaluate_email.assert_called_once()
    provider.revise_email.assert_called_once()
    drafts.save.assert_called_once()


def test_decision_reversal_on_final_review_blocks_fallback(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))

    def reject(**kwargs):
        if provider.evaluate_email.call_count == 3:
            tracker.set_decision("A02", "Interviewing")
        return REJECT

    provider.evaluate_email.side_effect = reject
    provider.revise_email.side_effect = lambda draft, **kwargs: draft.model_copy(
        update={"email_body": draft.email_body + " revised"}
    )
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(tmp_path))
    result = graph.run(change.model_dump(), thread_id="demo:A02")
    assert result["outcome"] == "skip" and "receipt" not in result
    assert tracker.get_application("A02").feedback_status == "Not started"
    assert not list(tmp_path.iterdir())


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


def test_return_to_original_draft_skips_third_review(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    event = tracker.set_decision("A02", "Rejected")
    provider = Mock(wraps=ReplayProvider(EXAMPLES / "feedback.json"))
    provider.evaluate_email.return_value = REJECT

    def cycle(draft, **kwargs):
        if provider.revise_email.call_count == 1:
            return draft.model_copy(update={"email_body": draft.email_body + " revised"})
        return provider.evaluate_email.call_args_list[0].kwargs["draft"].model_copy()

    provider.revise_email.side_effect = cycle
    store = Mock(wraps=LocalDraftStore(tmp_path))
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=store)
    state = graph.run(event.model_dump(), thread_id="cycle")
    assert state["used_fallback"] and state["revisions"] == 2
    assert provider.evaluate_email.call_count == 2
    store.save.assert_called_once_with(
        "A02",
        compose_draft(first_name="Mina", position="QA Engineer", strengths=[], growth_areas=[]),
    )
