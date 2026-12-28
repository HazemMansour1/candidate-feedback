"""Pydantic contracts for the tracker, the model and the draft provider."""

import re
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

Decision = Literal["Applied", "Interviewing", "Offer", "Hired", "Rejected", "Withdrawn"]
FeedbackStatus = Literal[
    "Not started",
    "Processing",
    "Draft created",
    "Review draft",  # Recognize older tracker rows so they stay ineligible.
    "Sent",
    "On hold",
    "Check Gmail",
    "Needs access",
]


ApplicationId = Annotated[str, Field(min_length=1, max_length=128)]
FeedbackText = Annotated[str, Field(min_length=1, max_length=500)]
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u0085\u2028\u2029]")
_LINK = re.compile(r"(?i)\b(?:[a-z][\w+.-]*://|mailto:|www\.|(?:[\w-]+\.)+[a-z]{2,}\b)")


class _Schema(BaseModel):
    """Use strict types and reject unexpected fields at every boundary."""

    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )


class DecisionChange(_Schema):
    """Minimal event for LangGraph. No names, addresses or raw notes."""

    application_id: ApplicationId
    previous_decision: Decision | None
    decision: Decision
    feedback_status: FeedbackStatus
    has_draft: bool


class Application(_Schema):
    """A normalized tracker row. Private fields are transient, even in model dumps."""

    source: str = Field(min_length=1, max_length=64)
    tracker_id: str = Field(min_length=1, max_length=256)
    application_id: ApplicationId
    first_name: str = Field(min_length=1, max_length=100, exclude=True, repr=False)
    position: str = Field(min_length=1, max_length=200)
    email: EmailStr = Field(exclude=True, repr=False)
    interview_notes: str = Field(max_length=20_000, exclude=True, repr=False)
    decision: Decision
    feedback_status: FeedbackStatus
    existing_draft_ref: str | None = Field(
        default=None, min_length=1, max_length=2048, exclude=True, repr=False
    )

    @field_validator("email", mode="before")
    @classmethod
    def bare_address(cls, value: object) -> object:
        if isinstance(value, str) and ("<" in value or ">" in value):
            raise ValueError("Provide only the candidate email address")
        return value

    @field_validator("email", "first_name", "position", mode="before")
    @classmethod
    def single_line(cls, value: object) -> object:
        if isinstance(value, str) and _CONTROL.search(value):
            raise ValueError("Expected a single line")
        return value

    def to_decision_change(self, previous_decision: Decision | None) -> DecisionChange:
        """Explicitly select the only fields that may enter the eligibility graph."""
        return DecisionChange(
            application_id=self.application_id,
            previous_decision=previous_decision,
            decision=self.decision,
            feedback_status=self.feedback_status,
            has_draft=self.existing_draft_ref is not None,
        )


class SanitizedFeedback(_Schema):
    """Local extraction output. Keep the full object out of graph state and logs."""

    safe_strengths: list[FeedbackText] = Field(max_length=10)
    safe_growth_areas: list[FeedbackText] = Field(max_length=10)
    flagged_notes_removed: list[FeedbackText] = Field(max_length=100, exclude=True, repr=False)

    @model_validator(mode="after")
    def reject_repeated_remarks(self) -> Self:
        """Catch verbatim leaks if the model puts a flagged phrase in either safe list."""

        def normalize(text: str) -> str:
            return " ".join(text.casefold().split()).rstrip(".!?")

        safe = [normalize(text) for text in self.safe_strengths + self.safe_growth_areas]
        for note in self.flagged_notes_removed:
            phrase = normalize(note)
            if phrase and any(phrase in text for text in safe):
                raise ValueError("Flagged remarks cannot be included in feedback")
        return self

    def email_input(self) -> dict[str, list[str]]:
        """Only these two lists go to the email writer."""
        return {"strengths": self.safe_strengths, "growth_areas": self.safe_growth_areas}


class GeneratedEmail(_Schema):
    """Model-written interview follow-up, without the greeting or signature."""

    subject: str = Field(min_length=1, max_length=150)
    body: list[Annotated[str, Field(min_length=1, max_length=900)]] = Field(
        min_length=3, max_length=4
    )


class EmailDraft(_Schema):
    """The writer supplies only the subject and body. The tracker owns the recipient."""

    email_subject: str = Field(min_length=1, max_length=150)
    email_body: str = Field(min_length=1, max_length=5000)

    @field_validator("email_subject", mode="before")
    @classmethod
    def check_header(cls, value: object) -> object:
        if isinstance(value, str) and _CONTROL.search(value):
            raise ValueError("The subject must be a single line")
        return value

    @field_validator("email_subject", "email_body")
    @classmethod
    def reject_links(cls, value: str) -> str:
        if _LINK.search(value):
            raise ValueError("Drafts cannot include links")
        return value

    def email_content(self) -> dict[str, str]:
        return {"subject": self.email_subject, "body": self.email_body}


class EmailEvaluation(_Schema):
    """An approval has no corrections. A revision needs at least one."""

    approved: bool
    revision_instructions: list[FeedbackText] = Field(max_length=8)

    @model_validator(mode="after")
    def check_instructions(self) -> Self:
        if self.approved and self.revision_instructions:
            raise ValueError("An approved draft cannot have revision instructions")
        if not self.approved and not self.revision_instructions:
            raise ValueError("A revision requires at least one instruction")
        return self


class DraftReceipt(_Schema):
    """Confirmation from the draft provider. Local test drafts can omit the Gmail link."""

    draft_id: str = Field(min_length=1, max_length=256)
    view_url: HttpUrl | None = None

    @field_validator("view_url")
    @classmethod
    def check_gmail_link(cls, url: HttpUrl | None) -> HttpUrl | None:
        if url is not None and (
            url.scheme != "https"
            or url.host != "mail.google.com"
            or url.username
            or url.password
            or url.port != 443
        ):
            raise ValueError("Expected an HTTPS Gmail link")
        return url
