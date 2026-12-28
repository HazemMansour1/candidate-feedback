"""Four agent tools bound to one application and one finalized email."""

from dataclasses import dataclass, field
from typing import Literal

from langchain_core.tools import BaseTool, tool

from candidate_feedback.google_workspace import operations as google
from candidate_feedback.schemas import Application, DraftReceipt, EmailDraft


@dataclass
class DraftContext:
    """Private to one workflow run. Only verified drafts can be registered."""

    application: Application
    row: int
    draft: EmailDraft = field(repr=False)
    receipt: DraftReceipt | None = field(default=None, init=False, repr=False)
    status: Literal["ready", "creating", "verified", "updating", "completed", "needs_review"] = (
        field(default="ready", init=False)
    )


_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}


def build_agent_tools(context: DraftContext, sheets, gmail) -> list[BaseTool]:
    """Keep Google sessions, recipient, content and tracker coordinates out of tool inputs."""
    app = context.application

    async def current_application():
        current = await google.read_application(sheets, app.tracker_id, context.row)
        if current.application_id != app.application_id:
            raise ValueError("Application moved")
        return current

    @tool(args_schema=_NO_ARGS)
    async def check_application_status() -> dict:
        """Check whether the current application is still eligible for a draft."""
        try:
            current = await current_application()
        except Exception:
            return {"eligible": False, "error": "Unable to confirm application"}
        try:
            google.require_eligible(current)
            eligible = current == app and context.status == "ready"
        except ValueError:
            eligible = False
        return {
            "eligible": eligible,
            "decision": current.decision,
            "feedback_status": current.feedback_status,
        }

    @tool(args_schema=_NO_ARGS)
    async def check_existing_draft() -> dict:
        """Check whether Sheets has a draft registered for this application ID."""
        try:
            registered = await google.check_existing_draft(sheets, app)
        except Exception:
            return {"error": "Unable to confirm draft registration"}
        return {"draft_registered": registered is not None}

    @tool(args_schema=_NO_ARGS)
    async def create_gmail_draft() -> str:
        """Create and verify the finalized unsent draft once. Stop on needs_review."""
        if context.status != "ready":
            return context.status
        # Claim the attempt before awaiting Google, even if two calls arrive together.
        context.status = "creating"
        try:
            if await current_application() != app:
                raise ValueError("Application changed")
            created = await google.create_draft(sheets, gmail, app, context.draft)
            context.receipt = await google.verify_draft(gmail, app, context.draft, created)
            context.status = "verified"
        except Exception:
            # Gmail may have saved the draft even if the response was lost.
            context.status = "needs_review"
        return context.status

    @tool(args_schema=_NO_ARGS)
    async def mark_draft_created() -> str:
        """Register the verified draft in Sheets. Stop on completed or needs_review."""
        if context.status != "verified" or context.receipt is None:
            return context.status
        context.status = "updating"
        try:
            await google.mark_created(sheets, context.row, app, context.receipt)
            context.status = "completed"
        except Exception:
            context.status = "needs_review"
        return context.status

    return [check_application_status, check_existing_draft, create_gmail_draft, mark_draft_created]
