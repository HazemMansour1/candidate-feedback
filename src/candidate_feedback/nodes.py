"""Workflow steps that read LangGraph state and return updates."""

from candidate_feedback.drafting import compose_draft
from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.schemas import DecisionChange, DraftReceipt
from candidate_feedback.state import FeedbackState, RunContext
from candidate_feedback.trackers.memory import InMemoryTracker

MAX_REVISIONS = 2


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
    for key, empty in (
        ("feedback", {}),
        ("receipt", {}),
        ("revisions", 0),
        ("used_fallback", False),
    ):
        if key in state:
            update[key] = empty
    return update


def sanitize_feedback(
    state: FeedbackState, tracker: InMemoryTracker, provider: FeedbackProvider, context: RunContext
) -> dict[str, object]:
    """Read the current row locally and return only the two lists the writer needs."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    if row.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed since the trigger"}

    context.application = row
    if not row.interview_notes:
        return {"feedback": {"strengths": [], "growth_areas": []}}

    feedback = provider.sanitize(
        application_id=row.application_id, interview_notes=row.interview_notes
    )
    if tracker.get_application(change.application_id) != row:
        return {"outcome": "skip", "reason": "Application changed during sanitization"}
    if context.flagged_notes is not None:
        context.flagged_notes.extend(feedback.flagged_notes_removed)
    return {"feedback": feedback.email_input()}


def generate_email(
    state: FeedbackState,
    tracker: InMemoryTracker,
    provider: FeedbackProvider,
    context: RunContext,
) -> dict[str, object]:
    """Write the email in memory using the application we sanitized."""
    change = DecisionChange.model_validate(state["change"])
    row = tracker.get_application(change.application_id)
    if row != context.application or row.to_decision_change(change.previous_decision) != change:
        return {"outcome": "skip", "reason": "Application changed before writing"}
    context.draft = provider.generate_email(
        first_name=row.first_name, position=row.position, **state["feedback"]
    )

    return {"reason": "Email generated"}


def evaluate_email(
    state: FeedbackState, tracker: InMemoryTracker, provider: FeedbackProvider, context: RunContext
) -> dict[str, object]:
    """Review the current draft. Keep the reviewer's comments out of checkpoints."""
    row = context.application
    if row is None or context.draft is None:
        raise RuntimeError("No generated email for this run")
    if tracker.get_application(row.application_id) != row:
        return {"outcome": "skip", "reason": "Application changed before review"}

    context.evaluation = provider.evaluate_email(
        first_name=row.first_name, position=row.position, draft=context.draft, **state["feedback"]
    )
    if context.evaluation.approved:
        return {"outcome": "approved", "reason": "Email approved"}
    if state.get("revisions", 0) >= MAX_REVISIONS:
        return {"outcome": "fallback", "reason": "Revision limit reached without approval"}
    return {"outcome": "revise", "reason": "Email needs revision"}


def revise_email(
    state: FeedbackState, tracker: InMemoryTracker, provider: FeedbackProvider, context: RunContext
) -> dict[str, object]:
    """Only send a new draft back to the evaluator."""
    row = context.application
    if row is None or context.draft is None or context.evaluation is None:
        raise RuntimeError("No reviewed draft for this run")
    if tracker.get_application(row.application_id) != row:
        return {"outcome": "skip", "reason": "Application changed before revision"}

    context.rejected_drafts.append(context.draft)
    context.draft = provider.revise_email(
        first_name=row.first_name,
        position=row.position,
        draft=context.draft,
        evaluation=context.evaluation,
        **state["feedback"],
    )
    revisions = state.get("revisions", 0) + 1
    context.evaluation = None
    if context.draft in context.rejected_drafts:
        return {
            "outcome": "fallback",
            "reason": "Revision repeated a rejected draft",
            "revisions": revisions,
        }
    return {"outcome": "eligible", "reason": "Email revised", "revisions": revisions}


def neutral_fallback(state: FeedbackState, context: RunContext) -> dict[str, object]:
    """Use the neutral template when a revision repeats or runs out of attempts."""
    row = context.application
    exhausted = (
        state.get("revisions", 0) >= MAX_REVISIONS
        and context.evaluation is not None
        and not context.evaluation.approved
    )
    repeated = context.draft in context.rejected_drafts
    if row is None or state["outcome"] != "fallback" or not (exhausted or repeated):
        raise RuntimeError("Fallback requires a repeated or finally rejected draft")
    context.draft = compose_draft(
        first_name=row.first_name, position=row.position, strengths=[], growth_areas=[]
    )
    context.evaluation = None
    return {"used_fallback": True, "reason": "Neutral draft prepared"}


def save_draft(
    state: FeedbackState,
    tracker: InMemoryTracker,
    drafts: LocalDraftStore,
    context: RunContext,
) -> dict[str, object]:
    """Recheck the application and save only the draft from this run."""
    if context.draft is None:
        raise RuntimeError("No generated email for this run")
    change = DecisionChange.model_validate(state["change"])
    current = tracker.get_application(change.application_id)
    if (
        current != context.application
        or current.to_decision_change(change.previous_decision) != change
    ):
        return {"outcome": "skip", "reason": "Application changed before saving"}

    fallback = state["outcome"] == "fallback" and state.get("used_fallback", False)
    if not fallback and (context.evaluation is None or not context.evaluation.approved):
        raise RuntimeError("Cannot save an unapproved draft")

    receipt = drafts.save(current.application_id, context.draft)
    return {
        "outcome": "eligible",
        "used_fallback": fallback,
        "receipt": receipt.model_dump(mode="json"),
    }


def update_tracker(
    state: FeedbackState, tracker: InMemoryTracker, context: RunContext
) -> dict[str, object]:
    """Mark the application only after the draft store confirmed the save."""
    if context.application is None:
        raise RuntimeError("Missing application snapshot for the saved draft")
    receipt = DraftReceipt.model_validate(state["receipt"])
    tracker.record_draft(context.application.application_id, receipt, expected=context.application)
    return {"reason": "Draft created and tracker updated"}
