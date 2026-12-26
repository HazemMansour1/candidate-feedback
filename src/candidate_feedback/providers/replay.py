"""Prepared extractions and complete email responses for the offline demo."""

from pathlib import Path

from pydantic import TypeAdapter

from candidate_feedback.schemas import (
    EmailDraft,
    EmailEvaluation,
    GeneratedEmail,
    SanitizedFeedback,
)
from candidate_feedback.workflow.drafting import fallback_email, format_email


class ReplayProvider:
    """Look up the fictional response for one application, without calling a model."""

    def __init__(self, path: Path):
        self._samples = TypeAdapter(dict[str, dict[str, object]]).validate_json(path.read_bytes())

    def sanitize(self, *, application_id: str, interview_notes: str) -> SanitizedFeedback:
        """Use the ID to look up the sample. Replay never interprets the notes."""
        if application_id not in self._samples:
            raise ValueError("No feedback sample for this application")
        return SanitizedFeedback.model_validate(self._samples[application_id]["feedback"])

    def generate_email(
        self, *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
    ) -> EmailDraft:
        """Replay the complete sample written for this exact role and evidence."""
        if not strengths and not growth_areas:
            return fallback_email(first_name, position)
        for sample in self._samples.values():
            if sample.get("position") != position:
                continue
            evidence = SanitizedFeedback.model_validate(sample["feedback"])
            if strengths == evidence.safe_strengths and growth_areas == evidence.safe_growth_areas:
                return format_email(first_name, GeneratedEmail.model_validate(sample["email"]))
        raise ValueError("No prepared email for this evidence")

    def evaluate_email(self, *, draft: EmailDraft, **inputs) -> EmailEvaluation:
        """Offline replay checks for an exact match with the prepared example."""
        approved = draft == self.generate_email(**inputs)
        return EmailEvaluation(
            approved=approved,
            revision_instructions=[] if approved else ["Restore the prepared feedback."],
        )

    def revise_email(
        self, *, draft: EmailDraft, evaluation: EmailEvaluation, **inputs
    ) -> EmailDraft:
        return draft if evaluation.approved else self.generate_email(**inputs)
