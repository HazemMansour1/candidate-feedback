"""Shared state for a single application in LangGraph."""

from typing import Literal, NotRequired, TypedDict


class FeedbackState(TypedDict):
    """Start with a validated decision change. Nodes add the remaining fields."""

    change: dict[str, object]
    outcome: NotRequired[Literal["eligible", "skip"]]
    reason: NotRequired[str]

    # Keep raw notes, removed remarks and personalized email text out of checkpoints.
    feedback: NotRequired[dict[str, list[str]]]  # SanitizedFeedback.email_input()
    receipt: NotRequired[dict[str, str | None]]  # DraftReceipt.model_dump(mode="json")
