"""Compose a plain-text email from the demo's candidate-facing feedback."""

from pydantic import ValidationError

from candidate_feedback.schemas import EmailDraft


def compose_draft(
    *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
) -> EmailDraft:
    """Use the neutral template when feedback is empty or fails email validation."""
    subject = f"Your {position} application"
    opening = (
        f"Hi {first_name},\n\n"
        f"Thank you for taking the time to interview for the {position} role. "
        "We've decided not to move forward with your application."
    )
    closing = "We wish you well in your job search.\n\nBest,\nThe recruiting team"
    if strengths or growth_areas:
        paragraphs = [opening, " ".join(strengths), " ".join(growth_areas), closing]
        body = "\n\n".join(part for part in paragraphs if part)
        try:
            return EmailDraft(email_subject=subject, email_body=body)
        except ValidationError:
            # Drop unsuitable feedback (e.g. a link) and validate the neutral draft below.
            pass
    return EmailDraft(email_subject=subject, email_body=f"{opening}\n\n{closing}")
