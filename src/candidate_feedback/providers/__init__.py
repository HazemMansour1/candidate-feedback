"""Model providers for offline replay and local Ollama inference."""

from typing import Protocol

from candidate_feedback.schemas import EmailDraft, SanitizedFeedback


class FeedbackProvider(Protocol):
    """The two operations LangGraph needs from either provider."""

    def sanitize(self, *, application_id: str, interview_notes: str) -> SanitizedFeedback: ...

    def generate_email(
        self, *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
    ) -> EmailDraft: ...
