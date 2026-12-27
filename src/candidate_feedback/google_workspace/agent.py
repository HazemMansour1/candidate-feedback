"""Run the post-generation agent for one finalized draft."""

import json
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from candidate_feedback.google_workspace.tools import DraftContext, build_agent_tools
from candidate_feedback.providers.gemini import GeminiAgent
from candidate_feedback.settings import LOCAL_AGENT_MODEL, Settings

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "agent.txt").read_text(encoding="utf-8")


def agent_model():
    settings = Settings()
    if settings.agent_provider == "gemini":
        return GeminiAgent(settings)

    try:
        from langchain_ollama import ChatOllama
    except ImportError:
        raise RuntimeError(
            "For a Qwen draft agent, run uv sync --locked --extra integrations "
            "or set FEEDBACK_AGENT_PROVIDER=gemini."
        ) from None

    return ChatOllama(
        model=LOCAL_AGENT_MODEL,
        base_url=str(settings.ollama_host),
        temperature=0,
        reasoning=False,
        client_kwargs={"trust_env": False, "follow_redirects": False},
    )


async def run_agent(context: DraftContext, sheets, gmail, *, model=None) -> tuple[str, list[str]]:
    """Return the verified outcome and tool names without exposing private draft data."""
    tools = build_agent_tools(context, sheets, gmail)
    bound = (model if model is not None else agent_model()).bind_tools(tools)
    sequence = [tool.name for tool in tools]
    calls = []
    outcome = "needs_review"

    async def agent(state: MessagesState):
        messages = state["messages"]
        # Qwen can narrate the next step instead of emitting a tool call.
        if not isinstance(bound, GeminiAgent):
            name = sequence[len(calls)]
            instruction = HumanMessage(f"Call {name} now with {{}}. Respond only with a tool call.")
            messages = [*messages, instruction]
        reply = await bound.ainvoke(messages)
        return {"messages": [reply]}

    def before_tool(state: MessagesState):
        reply = state["messages"][-1]
        if reply.invalid_tool_calls or len(reply.tool_calls) != 1:
            return END
        call = reply.tool_calls[0]
        name = call["name"]
        # Only the next step can run. Stop on retries or out-of-order requests.
        if call["args"] or name != sequence[len(calls)]:
            return END
        if name == "mark_draft_created" and context.status != "verified":
            return END
        calls.append(name)
        return "tools"

    def after_tool(state: MessagesState):
        nonlocal outcome
        result: ToolMessage = state["messages"][-1]
        if result.status == "error" or context.status == "needs_review":
            return END
        if context.status == "completed":
            outcome = "completed"
            return END
        if result.name in {"check_application_status", "check_existing_draft"}:
            data = json.loads(result.content)
            if "error" in data:
                return END
            if data.get("eligible") is False or data.get("draft_registered") is True:
                if context.status == "ready":
                    outcome = "skipped"
                return END
        return END if len(calls) >= len(sequence) else "agent"

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors="Tool failed"))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", before_tool, ["tools", END])
    graph.add_conditional_edges("tools", after_tool, ["agent", END])
    messages = [SystemMessage(PROMPT), HumanMessage("Process the current application.")]
    await graph.compile().ainvoke({"messages": messages})
    return outcome, calls
