"""Shared interview follow-up layout for live and offline drafts."""

from pathlib import Path

from pydantic import ValidationError

from candidate_feedback.schemas import EmailDraft, GeneratedEmail

DECISION = "We're sorry to share that we've decided not to move forward with your application."
SIGNATURE = "Warm regards,\nThe Recruiting Team"


def fallback_email(first_name: str, position: str) -> EmailDraft:
    """Use the same reviewed text for missing evidence and exhausted revisions."""
    template = Path(__file__).with_name("prompts") / "full_email" / "neutral.txt"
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


def _layout(position: str, praise: bool, gap: bool) -> tuple[str, str, str]:
    if praise and gap:
        return (
            f"Thank you for interviewing for the {position} role",
            f"Thanks again for taking the time to interview for the {position} role.",
            "We're grateful for the time you gave us and wish you all the best in your search.",
        )
    if praise:
        return (
            f"Update on your {position} interview",
            f"It was great speaking with you about the {position} role.",
            "Thank you for sharing your work with us. "
            "We wish you all the best with your next step.",
        )
    return (
        f"Following up on your {position} interview",
        f"Thanks for making time to speak with us about the {position} role.",
        "We know this may be disappointing. We wish you all the best in your search.",
    )


def compose_draft(
    *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
) -> EmailDraft:
    """Keep recognition with the thanks and role-specific feedback with the decision."""
    praise = " ".join(" ".join(strengths).split())
    gap = " ".join(" ".join(growth_areas).split())
    if not praise and not gap:
        return fallback_email(first_name, position)
    subject, opening, closing = _layout(position, bool(praise), bool(gap))
    parts = [
        f"Hi {first_name},",
        f"{opening} {praise}".strip(),
        f"{DECISION} {gap}".strip(),
        closing,
        SIGNATURE,
    ]
    try:
        return EmailDraft(email_subject=subject, email_body="\n\n".join(parts))
    except ValidationError:
        return fallback_email(first_name, position)


def editable_feedback(
    draft: EmailDraft, first_name: str, position: str, praise: bool, gap: bool
) -> str | None:
    """Validate the fixed text and return just the two model-written passages."""
    subject, opening, closing = _layout(position, praise, gap)
    parts = draft.email_body.replace("\r\n", "\n").split("\n\n")
    if (
        draft.email_subject != subject
        or len(parts) != 5
        or parts[0] != f"Hi {first_name},"
        or parts[3:] != [closing, SIGNATURE]
    ):
        return None
    feedback = []
    for paragraph, prefix, required in [(parts[1], opening, praise), (parts[2], DECISION, gap)]:
        if not required and paragraph == prefix:
            continue
        if not required or not paragraph.startswith(prefix + " ") or "\n" in paragraph:
            return None
        text = paragraph[len(prefix) + 1 :].strip()
        if not text:
            return None
        feedback.append(text)
    return " ".join(feedback)
