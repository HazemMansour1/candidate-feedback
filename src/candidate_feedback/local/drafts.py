"""Save unaddressed email previews on disk. No mailbox or network required."""

import re
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

from candidate_feedback.schemas import DraftReceipt, EmailDraft


class LocalDraftStore:
    def __init__(self, directory: Path):
        self.directory = directory

    def save(self, application_id: str, draft: EmailDraft) -> DraftReceipt:
        """Reuse an identical preview on reruns and preserve any edits made by hand."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", application_id):
            raise ValueError("Invalid application ID for a local draft")

        message = EmailMessage(policy=SMTP)
        message["X-Unsent"] = "1"
        message["Subject"] = draft.email_subject
        message.set_content(draft.email_body)
        content = message.as_bytes()

        draft_id = f"local-{application_id}"
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{draft_id}.eml"
        try:
            with path.open("xb") as file:
                file.write(content)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != content:
                raise ValueError(
                    f"Draft content differs. Move {path.name} before retrying."
                ) from None
        return DraftReceipt(draft_id=draft_id)
