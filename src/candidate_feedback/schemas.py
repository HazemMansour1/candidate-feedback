"""Validated, provider-independent input to the eligibility check."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Decision = Literal["Applied", "Interviewing", "Offer", "Hired", "Rejected", "Withdrawn"]
FeedbackStatus = Literal[
    "Not started",
    "Processing",
    "Draft created",
    "Review draft",
    "Sent",
    "On hold",
    "Check Gmail",
    "Needs access",
]


class DecisionChange(BaseModel):
    """An observed transition. Names, addresses and interview notes stay out of this input."""

    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )

    application_id: str = Field(min_length=1, max_length=128)
    previous_decision: Decision | None
    decision: Decision
    feedback_status: FeedbackStatus
    has_draft: bool
