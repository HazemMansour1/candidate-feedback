"""Connect the workflow nodes and run the graph for one application."""

from collections.abc import Callable

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from candidate_feedback.local.drafts import LocalDraftStore
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.observability.tracing import WorkflowTrace
from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.schemas import DecisionChange
from candidate_feedback.workflow.nodes import (
    check_application,
    evaluate_email,
    generate_email,
    neutral_fallback,
    revise_email,
    sanitize_feedback,
    save_draft,
    update_tracker,
)
from candidate_feedback.workflow.state import FeedbackState, RunContext


def _outcome(state: FeedbackState) -> str:
    return state["outcome"]


def _with_context(step, *services):
    """Pass the same run context to every step without persisting it in state."""

    def run(state, runtime):
        return step(state, *services, runtime.context)

    return run


def _add_review(builder, tracker, provider, destination):
    """Both local and Google drafts must pass through this review loop."""
    builder.add_node("generate_email", _with_context(generate_email, tracker, provider))
    builder.add_node("evaluate_email", _with_context(evaluate_email, tracker, provider))
    builder.add_node("revise_email", _with_context(revise_email, tracker, provider))
    builder.add_node("neutral_fallback", _with_context(neutral_fallback))

    builder.add_conditional_edges(
        "sanitize_feedback", _outcome, {"eligible": "generate_email", "skip": END}
    )
    builder.add_conditional_edges(
        "generate_email", _outcome, {"eligible": "evaluate_email", "skip": END}
    )
    builder.add_conditional_edges(
        "evaluate_email",
        _outcome,
        {
            "approved": destination,
            "revise": "revise_email",
            "fallback": "neutral_fallback",
            "skip": END,
        },
    )
    builder.add_conditional_edges(
        "revise_email",
        _outcome,
        {"eligible": "evaluate_email", "fallback": "neutral_fallback", "skip": END},
    )
    builder.add_edge("neutral_fallback", destination)


def _run_context(observer: WorkflowTrace | None) -> RunContext:
    context = RunContext()
    if observer and observer.trace_content:
        observer.context = context
        context.flagged_notes = []
    return context


class FeedbackGraph:
    """Validate events before LangGraph can persist its initial input checkpoint."""

    def __init__(
        self,
        checkpointer: BaseCheckpointSaver | None = None,
        *,
        tracker: InMemoryTracker | None = None,
        provider: FeedbackProvider | None = None,
        drafts: LocalDraftStore | None = None,
        draft_agent: Callable | None = None,
    ):
        if draft_agent is not None and (drafts is not None or tracker is None or provider is None):
            raise ValueError("The draft agent requires a tracker, a provider and no local store")
        builder = StateGraph(FeedbackState, context_schema=RunContext)
        builder.add_node("check_application", check_application)
        builder.add_edge(START, "check_application")
        if tracker is None and provider is None and drafts is None:
            # A single-event preview checks eligibility only.
            builder.add_edge("check_application", END)
        elif tracker is None or provider is None:
            raise ValueError("Supply both a tracker and a feedback provider")
        else:
            builder.add_node(
                "sanitize_feedback", _with_context(sanitize_feedback, tracker, provider)
            )
            builder.add_conditional_edges(
                "check_application", _outcome, {"eligible": "sanitize_feedback", "skip": END}
            )
            if draft_agent is not None:
                _add_review(builder, tracker, provider, "draft_agent")
                builder.add_node("draft_agent", draft_agent)
                builder.add_edge("draft_agent", END)
            elif drafts is not None:
                _add_review(builder, tracker, provider, "save_draft")
                builder.add_node("save_draft", _with_context(save_draft, tracker, drafts))
                builder.add_node("update_tracker", _with_context(update_tracker, tracker))
                builder.add_conditional_edges(
                    "save_draft", _outcome, {"eligible": "update_tracker", "skip": END}
                )
                builder.add_edge("update_tracker", END)
            else:
                builder.add_edge("sanitize_feedback", END)
        self._graph = builder.compile(checkpointer=checkpointer)

    def run(
        self,
        event: dict[str, object],
        *,
        thread_id: str,
        observer: WorkflowTrace | None = None,
    ) -> FeedbackState:
        change = DecisionChange.model_validate(event)
        context = _run_context(observer)
        with tracing_context(enabled=False):
            return self._graph.invoke(
                {"change": change.model_dump()},
                {
                    "configurable": {"thread_id": thread_id},
                    "callbacks": [observer] if observer else [],
                },
                context=context,
            )

    async def arun(
        self, change: DecisionChange, *, observer: WorkflowTrace | None = None
    ) -> FeedbackState:
        """Run a live application without checkpointing private Google data."""
        context = _run_context(observer)
        with tracing_context(enabled=False):
            return await self._graph.ainvoke(
                {"change": change.model_dump()},
                {"callbacks": [observer] if observer else []},
                context=context,
            )

    def snapshot(self, thread_id: str):
        return self._graph.get_state({"configurable": {"thread_id": thread_id}})
