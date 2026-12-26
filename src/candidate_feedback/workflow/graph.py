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
            # The single-event preview has no tracker or feedback samples.
            builder.add_edge("check_application", END)
        elif tracker is None or provider is None:
            raise ValueError("Supply both a tracker and a feedback provider")
        else:
            builder.add_node(
                "sanitize_feedback",
                lambda state, runtime: sanitize_feedback(state, tracker, provider, runtime.context),
            )
            builder.add_conditional_edges(
                "check_application",
                lambda state: state["outcome"],
                {"eligible": "sanitize_feedback", "skip": END},
            )
            if drafts is None and draft_agent is None:
                builder.add_edge("sanitize_feedback", END)
            else:
                builder.add_node(
                    "generate_email",
                    lambda state, runtime: generate_email(
                        state, tracker, provider, runtime.context
                    ),
                )
                builder.add_node(
                    "evaluate_email",
                    lambda state, runtime: evaluate_email(
                        state, tracker, provider, runtime.context
                    ),
                )
                builder.add_node(
                    "revise_email",
                    lambda state, runtime: revise_email(state, tracker, provider, runtime.context),
                )
                builder.add_node(
                    "neutral_fallback",
                    lambda state, runtime: neutral_fallback(state, runtime.context),
                )
                if draft_agent is not None:
                    destination = "draft_agent"
                    builder.add_node(destination, draft_agent)
                    builder.add_edge(destination, END)
                else:
                    destination = "save_draft"
                    builder.add_node(
                        "save_draft",
                        lambda state, runtime: save_draft(state, tracker, drafts, runtime.context),
                    )
                    builder.add_node(
                        "update_tracker",
                        lambda state, runtime: update_tracker(state, tracker, runtime.context),
                    )
                    builder.add_conditional_edges(
                        "save_draft",
                        lambda state: state["outcome"],
                        {"eligible": "update_tracker", "skip": END},
                    )
                    builder.add_edge("update_tracker", END)
                builder.add_conditional_edges(
                    "evaluate_email",
                    lambda state: state["outcome"],
                    {
                        "approved": destination,
                        "revise": "revise_email",
                        "fallback": "neutral_fallback",
                        "skip": END,
                    },
                )
                builder.add_conditional_edges(
                    "revise_email",
                    lambda state: state["outcome"],
                    {"eligible": "evaluate_email", "fallback": "neutral_fallback", "skip": END},
                )
                builder.add_edge("neutral_fallback", destination)
                for source, target in (
                    ("sanitize_feedback", "generate_email"),
                    ("generate_email", "evaluate_email"),
                ):
                    builder.add_conditional_edges(
                        source, lambda state: state["outcome"], {"eligible": target, "skip": END}
                    )
        self._graph = builder.compile(checkpointer=checkpointer)

    def run(
        self,
        event: dict[str, object],
        *,
        thread_id: str,
        observer: WorkflowTrace | None = None,
    ) -> FeedbackState:
        change = DecisionChange.model_validate(event)
        context = RunContext()
        if observer and observer.trace_content:
            observer.context = context
            context.flagged_notes = []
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
        context = RunContext()
        if observer and observer.trace_content:
            observer.context = context
            context.flagged_notes = []
        with tracing_context(enabled=False):
            return await self._graph.ainvoke(
                {"change": change.model_dump()},
                {"callbacks": [observer] if observer else []},
                context=context,
            )

    def snapshot(self, thread_id: str):
        return self._graph.get_state({"configurable": {"thread_id": thread_id}})
