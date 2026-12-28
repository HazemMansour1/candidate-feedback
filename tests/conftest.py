"""Keep the test suite independent of local credentials and runtime files."""

import os
from unittest.mock import Mock

import pytest

from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.schemas import EmailDraft, EmailEvaluation, SanitizedFeedback


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for key in list(os.environ):
        if key.startswith("FEEDBACK_") or key == "GEMINI_API_KEY":
            monkeypatch.delenv(key)


@pytest.fixture
def provider():
    """Stub model calls so graph tests exercise routing without network requests."""
    model = Mock(spec=FeedbackProvider)
    model.sanitize.return_value = SanitizedFeedback(
        safe_strengths=["Clear tests.", "Reproduced the issue."],
        safe_growth_areas=[],
        flagged_notes_removed=[],
    )
    model.generate_email.side_effect = lambda first_name, position, **kw: EmailDraft(
        email_subject=f"Update on your {position} interview",
        email_body=f"Hi {first_name},\n\nThank you for your time. We won't be moving forward.",
    )
    model.evaluate_email.return_value = EmailEvaluation(approved=True, revision_instructions=[])
    model.revise_email.side_effect = lambda draft, **kw: draft
    return model
