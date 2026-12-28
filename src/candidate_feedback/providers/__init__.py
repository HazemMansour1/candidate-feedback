"""Model providers for the feedback workflow."""

from typing import Protocol

from candidate_feedback.schemas import EmailDraft, EmailEvaluation, SanitizedFeedback


class FeedbackProvider(Protocol):
    """The feedback operations used by LangGraph."""

    def sanitize(self, *, interview_notes: str) -> SanitizedFeedback: ...

    def generate_email(
        self, *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
    ) -> EmailDraft: ...

    def evaluate_email(
        self,
        *,
        first_name: str,
        position: str,
        strengths: list[str],
        growth_areas: list[str],
        draft: EmailDraft,
    ) -> EmailEvaluation: ...

    def revise_email(
        self,
        *,
        first_name: str,
        position: str,
        strengths: list[str],
        growth_areas: list[str],
        draft: EmailDraft,
        evaluation: EmailEvaluation,
    ) -> EmailDraft: ...
