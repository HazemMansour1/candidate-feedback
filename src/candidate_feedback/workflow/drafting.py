"""Shared interview follow-up layout for live and offline drafts."""

from pathlib import Path

from pydantic import ValidationError

from candidate_feedback.schemas import EmailDraft, GeneratedEmail

SIGNATURE = "Warm regards,\nThe Recruiting Team"


def fallback_email(first_name: str, position: str) -> EmailDraft:
    """Use the same reviewed text for missing evidence and exhausted revisions."""
    template = Path(__file__).resolve().parents[1] / "prompts" / "neutral.txt"
    return EmailDraft(
        email_subject=f"Following up on your {position} interview",
        email_body=template.read_text(encoding="utf-8").format(
            first_name=first_name, position=position, signature=SIGNATURE
        ),
    )


def format_email(first_name: str, email: GeneratedEmail) -> EmailDraft:
    """Add the only two fixed parts of a full email."""
    body = "\n\n".join(email.body)
    return EmailDraft(
        email_subject=email.subject,
        email_body=f"Hi {first_name},\n\n{body}\n\n{SIGNATURE}",
    )


def editable_email(draft: EmailDraft, first_name: str) -> GeneratedEmail | None:
    """Check the fixed greeting and signature locally, keeping them out of model calls."""
    parts = draft.email_body.replace("\r\n", "\n").split("\n\n")
    if parts[0] != f"Hi {first_name}," or parts[-1] != SIGNATURE:
        return None
    try:
        return GeneratedEmail(subject=draft.email_subject, body=parts[1:-1])
    except ValidationError:
        return None
