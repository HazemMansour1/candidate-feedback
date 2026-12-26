"""Run the shared feedback graph on a single Google Sheets application."""

from candidate_feedback.google_workspace.agent import run_agent
from candidate_feedback.google_workspace.mcp import SERVERS, access_token, connect
from candidate_feedback.google_workspace.operations import find_application
from candidate_feedback.google_workspace.tools import DraftContext
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.observability.tracing import WorkflowTrace, local_tracing
from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import Decision
from candidate_feedback.settings import Settings
from candidate_feedback.workflow.graph import FeedbackGraph
from candidate_feedback.workflow.state import FeedbackState


async def run_google(
    sheets,
    gmail,
    spreadsheet_id: str,
    application_id: str,
    provider: FeedbackProvider,
    *,
    previous_decision: Decision | None = None,
    observer: WorkflowTrace | None = None,
) -> FeedbackState:
    """Use a snapshot for generation. The agent rechecks Sheets before writing."""
    row, application = await find_application(sheets, spreadsheet_id, application_id)

    if observer:
        observer.live = True
        observer.trace_content = observer.trace_content and application.email.endswith(
            "@example.com"
        )

    async def draft_agent(state, runtime):
        context = runtime.context
        approved = (
            state["outcome"] == "approved" and context.evaluation and context.evaluation.approved
        )
        neutral = state["outcome"] == "fallback" and state.get("used_fallback")
        if context.application != application or context.draft is None or not (approved or neutral):
            raise RuntimeError("Missing finalized draft for this application")
        draft = DraftContext(application, row, context.draft)
        outcome, calls = await run_agent(draft, sheets, gmail)
        if outcome == "completed":
            reason = "Gmail draft verified and tracker updated"
        elif outcome == "skipped":
            outcome, reason = "skip", "Application changed or already tracked"
        else:
            reason = "Check Gmail and Sheets before retrying"
        return {"outcome": outcome, "reason": reason, "tool_calls": calls}

    graph = FeedbackGraph(
        tracker=InMemoryTracker({application_id: application}),
        provider=provider,
        draft_agent=draft_agent,
    )
    return await graph.arun(application.to_decision_change(previous_decision), observer=observer)


async def run_live(
    spreadsheet_id: str, application_id: str, *, previous_decision: Decision | None = None
) -> FeedbackState:
    """Use the previous decision when called by the edit trigger."""
    token = access_token()
    provider = ModelProvider(Settings())
    try:
        async with (
            connect(SERVERS["Sheets"], token) as sheets,
            connect(SERVERS["Gmail"], token) as gmail,
        ):
            with local_tracing(provider.settings.live_langfuse) as client:
                observer = (
                    WorkflowTrace(
                        client,
                        mode=provider.model,
                        trace_content=provider.settings.live_trace_content,
                    )
                    if client
                    else None
                )
                return await run_google(
                    sheets,
                    gmail,
                    spreadsheet_id,
                    application_id,
                    provider,
                    previous_decision=previous_decision,
                    observer=observer,
                )
    except ExceptionGroup as exc:
        # MCP task groups can wrap errors containing private request details.
        error = exc
        while isinstance(error, ExceptionGroup):
            error = error.exceptions[0]
        raise RuntimeError(
            f"Workflow failed ({type(error).__name__}). Check Gmail and Sheets before retrying."
        ) from None
