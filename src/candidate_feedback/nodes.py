"""Workflow steps that read LangGraph state and return updates."""

from candidate_feedback.drafting import compose_draft
from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.schemas import DecisionChange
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
    state: FeedbackState, tracker: InMemoryTracker, provider: ReplayProvider
) -> dict[str, object]:
    """Read the current row locally and return only the two lists the writer needs."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    if row.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed since the trigger"}

    if not row.interview_notes:
        return {"feedback": {"strengths": [], "growth_areas": []}}

    feedback = provider.sanitize(row.application_id)
    return {"feedback": feedback.email_input()}


def create_draft(
    state: FeedbackState, tracker: InMemoryTracker, drafts: LocalDraftStore
) -> dict[str, object]:
    """Compose and save locally. Only the receipt enters the checkpoint."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    feedback = state["feedback"]
    draft = compose_draft(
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
