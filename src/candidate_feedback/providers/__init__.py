"""Model providers for offline replay and local Ollama inference."""

from typing import Protocol

from candidate_feedback.schemas import EmailDraft, EmailEvaluation, SanitizedFeedback


class FeedbackProvider(Protocol):
    """Operations shared by offline replay and local inference."""

    def sanitize(self, *, application_id: str, interview_notes: str) -> SanitizedFeedback: ...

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
