"""Hand-written extraction responses for the offline demo."""

from pathlib import Path

from pydantic import TypeAdapter

from candidate_feedback.drafting import compose_draft
from candidate_feedback.schemas import SanitizedFeedback


class ReplayProvider:
    """Look up the fictional response for one application, without calling a model."""

    def __init__(self, path: Path):
        self._samples = TypeAdapter(dict[str, object]).validate_json(path.read_bytes())

    def sanitize(self, *, application_id: str, interview_notes: str) -> SanitizedFeedback:
        """Use the ID to look up the sample. Replay never interprets the notes."""
        if application_id not in self._samples:
            raise ValueError("No feedback sample for this application")
        return SanitizedFeedback.model_validate(self._samples[application_id])

    generate_email = staticmethod(compose_draft)
