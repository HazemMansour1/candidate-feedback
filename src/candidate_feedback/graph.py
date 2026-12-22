"""First LangGraph node. This milestone stops at eligibility."""

from typing import Literal, NotRequired, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from candidate_feedback.schemas import DecisionChange


class FeedbackState(TypedDict):
    change: dict[str, object]
    outcome: NotRequired[Literal["eligible", "skip"]]
    reason: NotRequired[str]


def check_application(state: FeedbackState) -> dict[str, str]:
    change = DecisionChange.model_validate(state["change"])
    if change.decision != "Rejected" or change.previous_decision == "Rejected":
        return {"outcome": "skip", "reason": "No new rejection"}
    if change.has_draft or change.feedback_status != "Not started":
        return {"outcome": "skip", "reason": "Feedback already tracked"}
    return {"outcome": "eligible", "reason": "New rejection awaiting feedback"}


class FeedbackGraph:
    """Validate events before LangGraph can persist its initial input checkpoint."""

    def __init__(self, checkpointer: BaseCheckpointSaver | None = None):
        builder = StateGraph(FeedbackState)
        builder.add_node("check_application", check_application)
        builder.add_edge(START, "check_application")
        builder.add_edge("check_application", END)
        self._graph = builder.compile(checkpointer=checkpointer)

    def run(self, event: dict[str, object], *, thread_id: str) -> FeedbackState:
        change = DecisionChange.model_validate(event)
        with tracing_context(enabled=False):
            return self._graph.invoke(
                {"change": change.model_dump()}, {"configurable": {"thread_id": thread_id}}
            )

    def snapshot(self, thread_id: str):
        return self._graph.get_state({"configurable": {"thread_id": thread_id}})
