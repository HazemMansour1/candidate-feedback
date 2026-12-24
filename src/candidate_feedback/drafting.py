"""Shared layout for offline, generated and revised drafts."""

from pydantic import ValidationError

from candidate_feedback.schemas import EmailDraft

DECISION = "Unfortunately, we've decided not to move forward with your application at this time."
SIGNATURE = "Warm regards,\nThe Recruiting Team"
ENCOURAGEMENT = " We hope you continue to build on that strength in your next role."


def compose_draft(
    *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
) -> EmailDraft:
    """Keep the decision separate and group candidate-facing feedback into one paragraph."""
    subject = f"An update on your {position} application"
    opening = (
        f"Thank you for your interest in the {position} role and for taking the time to "
        "interview with us. It was a pleasure to learn more about your experience."
    )
    closing = "Thank you again for considering us. We wish you every success in your job search."
    feedback = " ".join(" ".join(strengths + growth_areas).split())
    if strengths and not growth_areas:
        feedback += ENCOURAGEMENT

    def render(paragraph: str) -> EmailDraft:
        parts = [f"Hi {first_name},", opening, DECISION, paragraph, closing, SIGNATURE]
        return EmailDraft(email_subject=subject, email_body="\n\n".join(filter(None, parts)))

    try:
        return render(feedback)
    except ValidationError:
        # Drop unsuitable feedback (e.g. a link) and validate the neutral draft below.
        return render("")
