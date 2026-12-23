"""Connect the workflow nodes and run the graph for one application."""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.nodes import (
    check_application,
    create_draft,
    sanitize_feedback,
    update_tracker,
)
from candidate_feedback.providers import FeedbackProvider
from candidate_feedback.schemas import DecisionChange
from candidate_feedback.state import FeedbackState
from candidate_feedback.trackers.memory import InMemoryTracker


class FeedbackGraph:
    """Validate events before LangGraph can persist its initial input checkpoint."""

    def __init__(
        self,
        checkpointer: BaseCheckpointSaver | None = None,
        *,
        tracker: InMemoryTracker | None = None,
        provider: FeedbackProvider | None = None,
        drafts: LocalDraftStore | None = None,
    ):
        builder = StateGraph(FeedbackState)
        builder.add_node("check_application", check_application)
        builder.add_edge(START, "check_application")
        if tracker is None and provider is None and drafts is None:
            # The single-event preview has no tracker or feedback samples.
            builder.add_edge("check_application", END)
        elif tracker is None or provider is None:
            raise ValueError("Supply both a tracker and a feedback provider")
        else:
            builder.add_node(
                "sanitize_feedback", lambda state: sanitize_feedback(state, tracker, provider)
            )
            builder.add_conditional_edges(
                "check_application",
                lambda state: state["outcome"],
                {"eligible": "sanitize_feedback", "skip": END},
            )
            if drafts is None:
                builder.add_edge("sanitize_feedback", END)
            else:
                builder.add_node(
                    "create_draft", lambda state: create_draft(state, tracker, provider, drafts)
                )
                builder.add_conditional_edges(
                    "sanitize_feedback",
                    lambda state: state["outcome"],
                    {"eligible": "create_draft", "skip": END},
                )
                builder.add_node("update_tracker", lambda state: update_tracker(state, tracker))
                builder.add_conditional_edges(
                    "create_draft",
                    lambda state: state["outcome"],
                    {"eligible": "update_tracker", "skip": END},
                )
                builder.add_edge("update_tracker", END)
        self._graph = builder.compile(checkpointer=checkpointer)

    def run(self, event: dict[str, object], *, thread_id: str) -> FeedbackState:
        change = DecisionChange.model_validate(event)
        with tracing_context(enabled=False):
            return self._graph.invoke(
                {"change": change.model_dump()}, {"configurable": {"thread_id": thread_id}}
            )

    def snapshot(self, thread_id: str):
        return self._graph.get_state({"configurable": {"thread_id": thread_id}})
