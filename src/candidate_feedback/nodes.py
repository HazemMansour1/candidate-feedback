"""Workflow steps that read LangGraph state and return updates."""

from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.schemas import DecisionChange, DraftReceipt
from candidate_feedback.state import FeedbackState
from candidate_feedback.trackers.memory import InMemoryTracker


def check_application(state: FeedbackState) -> dict[str, object]:
    """Only a new rejection with no existing feedback is eligible."""
    change = DecisionChange.model_validate(state["change"])
    if change.decision != "Rejected" or change.previous_decision == "Rejected":
        outcome, reason = "skip", "No new rejection"
    elif change.has_draft or change.feedback_status != "Not started":
        outcome, reason = "skip", "Feedback already tracked"
    else:
        outcome, reason = "eligible", "New rejection awaiting feedback"

    update: dict[str, object] = {"outcome": outcome, "reason": reason}
    # A new event can reuse a checkpointed thread from a previous rejection.
    if "feedback" in state:
        update["feedback"] = {}
    if "receipt" in state:
        update["receipt"] = {}
    return update


def sanitize_feedback(
    state: FeedbackState, tracker: InMemoryTracker, provider: FeedbackProvider
) -> dict[str, object]:
    """Read the current row locally and return only the two lists the writer needs."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    if row.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed since the trigger"}

    if not row.interview_notes:
        return {"feedback": {"strengths": [], "growth_areas": []}}

    feedback = provider.sanitize(
        application_id=row.application_id, interview_notes=row.interview_notes
    )
    if tracker.get_application(change.application_id) != row:
        return {"outcome": "skip", "reason": "Application changed during sanitization"}
    return {"feedback": feedback.email_input()}


def create_draft(
    state: FeedbackState,
    tracker: InMemoryTracker,
    provider: FeedbackProvider,
    drafts: LocalDraftStore,
) -> dict[str, object]:
    """Compose and save locally. Only the receipt enters the checkpoint."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    if row.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed before writing"}
    feedback = state["feedback"]
    draft = provider.generate_email(
        first_name=row.first_name,
        position=row.position,
        strengths=feedback["strengths"],
        growth_areas=feedback["growth_areas"],
    )

    # HR may have changed the application while the email was being written.
    current = tracker.get_application(change.application_id)
    if current != row or current.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed before saving"}

    receipt = drafts.save(row.application_id, draft)
    return {"receipt": receipt.model_dump(mode="json")}


def update_tracker(state: FeedbackState, tracker: InMemoryTracker) -> dict[str, object]:
    """Mark the application only after the draft store confirmed the save."""
    change = DecisionChange.model_validate(state["change"])
    receipt = DraftReceipt.model_validate(state["receipt"])
    tracker.record_draft(change.application_id, receipt)
    return {"reason": "Draft created and tracker updated"}
