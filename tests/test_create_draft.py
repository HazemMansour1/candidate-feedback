from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from candidate_feedback.experiments.demo import load_applications
from candidate_feedback.local.drafts import LocalDraftStore
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.workflow.drafting import fallback_email
from candidate_feedback.workflow.graph import FeedbackGraph
from candidate_feedback.workflow.nodes import (
    evaluate_email,
    generate_email,
    sanitize_feedback,
    save_draft,
)
from candidate_feedback.workflow.state import FeedbackState, RunContext

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_generation_and_saving_are_separate(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    state: FeedbackState = {"change": change.model_dump(), "outcome": "eligible"}
    context = RunContext()
    provider = ReplayProvider(EXAMPLES / "feedback.json")
    state.update(sanitize_feedback(state, tracker, provider, context))
    update = generate_email(state, tracker, provider, context)
    assert update == {"reason": "Email generated"}
    assert context.draft is not None
    assert not list(tmp_path.iterdir())

    with pytest.raises(RuntimeError, match="unapproved"):
        save_draft(state, tracker, LocalDraftStore(tmp_path), context)
    assert evaluate_email(state, tracker, provider, context)["outcome"] == "approved"
    result = save_draft(state, tracker, LocalDraftStore(tmp_path), context)
    path = tmp_path / "local-A02.eml"
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    assert message.get_content().splitlines() == context.draft.email_body.splitlines()
    assert result["receipt"]["draft_id"] == "local-A02"
    assert tracker.get_application("A02").feedback_status == "Not started"


def test_save_requires_a_draft_from_this_run(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    with pytest.raises(RuntimeError, match="No generated email"):
        save_draft(
            {"change": change.model_dump()}, tracker, LocalDraftStore(tmp_path), RunContext()
        )
    assert not list(tmp_path.iterdir())


def test_only_the_receipt_returns_to_the_graph(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    with SqliteSaver.from_conn_string(str(tmp_path / "state.sqlite")) as saver:
        graph = FeedbackGraph(
            saver,
            tracker=tracker,
            provider=ReplayProvider(EXAMPLES / "feedback.json"),
            drafts=LocalDraftStore(tmp_path / "drafts"),
        )
        change = tracker.set_decision("A08", "Rejected")
        result = graph.run(change.model_dump(), thread_id="demo:A08")
        assert result["receipt"] == {"draft_id": "local-A08", "view_url": None}
        row = tracker.get_application("A08")
        assert row.feedback_status == "Draft created"
        assert row.existing_draft_ref == "local-A08"
        assert row.decision == "Rejected"
        assert tracker.get_application("A03").feedback_status == "Not started"
        path = tmp_path / "drafts" / "local-A08.eml"
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        assert message["Subject"] == "Update on your Data Analyst interview"
        assert "Hi Omar," in message.get_content()
        for checkpoint in saver.list(None):
            for private in (
                "Hi Omar",
                "omar@example.com",
                "Update on your Data Analyst interview",
                "Too quiet",
            ):
                assert private not in repr(checkpoint)
        # Redelivery of the original event must also see the updated tracker.
        skipped = graph.run(change.model_dump(), thread_id="demo:A08")
        assert skipped["outcome"] == "skip"
        assert not skipped.get("receipt")
        assert list(path.parent.iterdir()) == [path]


def test_reversal_during_composition_prevents_saving(tmp_path, monkeypatch):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")

    def reverse_decision(**kwargs):
        tracker.set_decision("A02", "Interviewing")
        return generate(**kwargs)

    provider = ReplayProvider(EXAMPLES / "feedback.json")
    generate = provider.generate_email
    monkeypatch.setattr(provider, "generate_email", reverse_decision)
    graph = FeedbackGraph(
        tracker=tracker,
        provider=provider,
        drafts=LocalDraftStore(tmp_path),
    )
    result = graph.run(change.model_dump(), thread_id="demo:A02")
    assert result["outcome"] == "skip"
    assert "receipt" not in result
    assert tracker.get_application("A02").feedback_status == "Not started"
    assert not list(tmp_path.iterdir())


def test_notes_changed_during_save_leave_new_record_untouched(tmp_path, monkeypatch):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A02", "Rejected")
    drafts = LocalDraftStore(tmp_path)
    save = drafts.save

    def save_during_edit(application_id, draft):
        receipt = save(application_id, draft)
        # Simulate a spreadsheet edit that leaves the decision unchanged.
        tracker._rows[application_id].interview_notes = "Revised notes"
        return receipt

    monkeypatch.setattr(drafts, "save", save_during_edit)
    graph = FeedbackGraph(
        tracker=tracker, provider=ReplayProvider(EXAMPLES / "feedback.json"), drafts=drafts
    )
    with pytest.raises(RuntimeError, match="application changed"):
        graph.run(change.model_dump(), thread_id="demo:A02")
    assert (tmp_path / "local-A02.eml").is_file()
    current = tracker.get_application("A02")
    assert current.interview_notes == "Revised notes"
    assert current.feedback_status == "Not started"
    assert current.existing_draft_ref is None


def test_failed_save_does_not_mark_the_application(tmp_path):
    tracker = InMemoryTracker(load_applications(EXAMPLES / "applications.json"))
    change = tracker.set_decision("A03", "Rejected")
    before = tracker.get_application("A03")
    (tmp_path / "local-A03.eml").write_bytes(b"manual edits")
    graph = FeedbackGraph(
        tracker=tracker,
        provider=ReplayProvider(EXAMPLES / "feedback.json"),
        drafts=LocalDraftStore(tmp_path),
    )
    with pytest.raises(ValueError, match="Draft content differs"):
        graph.run(change.model_dump(), thread_id="demo:A03")
    assert tracker.get_application("A03") == before


def test_replay_cannot_inject_unsaved_content():
    provider = ReplayProvider(EXAMPLES / "feedback.json")
    with pytest.raises(ValueError, match="No prepared email"):
        provider.generate_email(
            first_name="Sam",
            position="Analyst",
            strengths=["See https://example.com"],
            growth_areas=[],
        )
    neutral = fallback_email("Sam", "Analyst")
    assert "Hello Sam," in neutral.email_body
    assert "Analyst" in neutral.email_body


def test_local_drafts_are_repeatable_and_preserve_manual_edits(tmp_path):
    store = LocalDraftStore(tmp_path)
    draft = fallback_email("Jo", "Analyst")
    receipt = store.save("A06", draft)
    path = tmp_path / f"{receipt.draft_id}.eml"
    assert store.save("A06", draft) == receipt
    path.write_bytes(b"manual edits")
    with pytest.raises(ValueError, match="Draft content differs"):
        store.save("A06", draft)
    assert path.read_bytes() == b"manual edits"


@pytest.mark.parametrize("invalid_id", ["../other", "a/b", "a\\b", "file:stream"])
def test_application_id_cannot_select_an_output_path(tmp_path, invalid_id):
    draft = fallback_email("Jo", "Analyst")
    with pytest.raises(ValueError, match="Invalid application ID"):
        LocalDraftStore(tmp_path).save(invalid_id, draft)
    assert not list(tmp_path.iterdir())
