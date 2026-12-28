"""Shared state for a single application in LangGraph."""

from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

from candidate_feedback.schemas import Application, EmailDraft, EmailEvaluation


@dataclass(repr=False)
class RunContext:
    """Private data for one invocation, outside checkpointed graph state."""

    application: Application | None = None
    draft: EmailDraft | None = None
    evaluation: EmailEvaluation | None = None
    rejected_drafts: list[EmailDraft] = field(default_factory=list)
    flagged_notes: list[str] | None = None  # Only collected for detailed traces on fictional rows.


class FeedbackState(TypedDict):
    """Start with a validated decision change. Nodes add the remaining fields."""

    change: dict[str, object]
    outcome: NotRequired[
        Literal["eligible", "approved", "revise", "fallback", "skip", "completed", "needs_review"]
    ]
    tool_calls: NotRequired[list[str]]
    used_fallback: NotRequired[bool]
    revisions: NotRequired[int]
    reason: NotRequired[str]

    # Keep raw notes, removed remarks and personalized email text out of checkpoints.
    feedback: NotRequired[dict[str, list[str]]]  # SanitizedFeedback.email_input()
    receipt: NotRequired[dict[str, str | None]]  # DraftReceipt.model_dump(mode="json")
