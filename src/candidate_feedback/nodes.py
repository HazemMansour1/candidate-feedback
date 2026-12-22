"""Workflow steps that read LangGraph state and return updates."""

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
