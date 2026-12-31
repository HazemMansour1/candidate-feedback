"""Translate the demo's Sheets and Gmail operations to scoped Composio tools."""

import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode

from candidate_feedback.composio.bridge import execute
from candidate_feedback.schemas import Application, DraftReceipt, EmailDraft


@dataclass
class ComposioWorkspace:
    client: object
    accounts: dict[str, str]
    address: str
    sheet: str
    tab: str

    async def read(self, tracker, cells, *, formulas=False):
        if tracker != self.sheet:
            raise ValueError("Unexpected test tracker")
        data = await execute(
            self.client,
            self.accounts,
            "GOOGLESHEETS_VALUES_GET",
            spreadsheet_id=self.sheet,
            range=f"'{self.tab}'!{cells}",
            value_render_option="FORMULA" if formulas else "FORMATTED_VALUE",
        )
        return data.get("values", [])

    async def write(self, cells, rows, *, formula=False):
        await execute(
            self.client,
            self.accounts,
            "GOOGLESHEETS_VALUES_UPDATE",
            spreadsheet_id=self.sheet,
            range=f"'{self.tab}'!{cells}",
            values=rows,
            value_input_option="USER_ENTERED" if formula else "RAW",
        )

    async def create(self, application: Application, draft: EmailDraft) -> DraftReceipt:
        if application.tracker_id != self.sheet or not application.email.endswith("@example.com"):
            raise ValueError("Only fictional example.com recipients are allowed")
        # Keep the claim even on timeout. Gmail may have created the draft already.
        claims = Path("runs/composio-claims")
        claims.mkdir(exist_ok=True, parents=True)
        key = sha256(f"{self.sheet}/{application.application_id}".encode()).hexdigest()
        (claims / key).touch(exist_ok=False)
        saved = await execute(
            self.client,
            self.accounts,
            "GMAIL_CREATE_EMAIL_DRAFT",
            recipient_email=application.email,
            subject=draft.email_subject,
            body=draft.email_body,
            is_html=False,
            include_signature=False,
        )
        return DraftReceipt(draft_id=saved["id"])

    async def get_draft(self, draft_id):
        saved = await execute(
            self.client, self.accounts, "GMAIL_GET_DRAFT", draft_id=draft_id, format="full"
        )
        msg = saved["message"]
        labels = msg["labelIds"]
        message_id = msg["messageId"]
        if (
            "DRAFT" not in labels
            or "SENT" in labels
            or not re.fullmatch("[a-fA-F0-9]+", message_id)
        ):
            raise RuntimeError("Expected an unsent Gmail draft")
        headers = msg["payload"]["headers"]
        if (
            msg.get("cc")
            or msg.get("bcc")
            or any(item["name"].lower() in {"cc", "bcc"} and item.get("value") for item in headers)
        ):
            raise RuntimeError("Unexpected additional recipients")
        # Gmail's multi-account compose link uses the message ID, not the draft ID.
        link = (
            "https://mail.google.com/mail/?"
            + urlencode({"authuser": self.address})
            + "#drafts?compose="
            + message_id
        )
        return {
            "id": saved["id"],
            "toRecipients": [msg["to"]],
            "subject": msg["subject"],
            "plaintextBody": msg["messageText"],
            "viewUrl": link,
        }

    async def register(self, row, receipt, label):
        url = str(receipt.view_url)
        if '"' in url or receipt.view_url is None:
            raise ValueError("Invalid draft URL")
        formula = f'=HYPERLINK("{url}","{label}")'
        await self.write(f"G{row}:H{row}", [["Draft created", formula]], formula=True)
        if await self.read(self.sheet, f"H{row}", formulas=True) != [[formula]]:
            raise RuntimeError("Draft link verification failed")
