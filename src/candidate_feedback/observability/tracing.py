"""Local workflow timing and optional, selected fictional demo content."""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables.config import ensure_config

from candidate_feedback.observability.metrics import application_scores
from candidate_feedback.workflow.state import RunContext


@contextmanager
def local_tracing(enabled: bool):
    if not enabled:
        yield None
        return

    try:
        from langfuse import Langfuse
        from opentelemetry.sdk.trace import TracerProvider
    except ImportError as exc:
        raise RuntimeError("Install the observability extra to use --langfuse.") from exc

    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    config = root / "candidate-feedback" / "langfuse.env"
    try:
        keys = dict(line.split("=", 1) for line in config.read_text().splitlines() if "=" in line)
        if not keys["LF_PUBLIC_KEY"] or not keys["LF_SECRET_KEY"]:
            raise RuntimeError("Missing local Langfuse keys.")
        client = Langfuse(
            base_url="http://127.0.0.1:3000",
            public_key=keys["LF_PUBLIC_KEY"],
            secret_key=keys["LF_SECRET_KEY"],
            tracer_provider=TracerProvider(),
            timeout=3,
        )
    except (OSError, KeyError) as exc:
        raise RuntimeError("Run integrations/langfuse/local.py start first.") from exc

    try:
        yield client
    finally:
        client.flush()


class WorkflowTrace(BaseCallbackHandler):
    """One graph invocation. Trace workflow nodes and the restricted draft tools."""

    def __init__(self, client, *, trace_content=False, mode=None):
        self.client = client
        self.mode = mode
        self.live = False
        self.trace_content = trace_content
        self.context: RunContext | None = None
        self.spans = {}
        self.root_id = None

    def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, name=None, metadata=None, **kwargs
    ):
        if parent_run_id is None:
            self.root_id = run_id
            name = (
                "candidate-feedback-demo"
                if self.trace_content and not self.live
                else "candidate-feedback"
            )
            self.spans[run_id] = (name, self.client.start_observation(name=name))
        elif (
            parent_run_id == self.root_id
            and name
            and name == (metadata or {}).get("langgraph_node")
        ):
            _, root = self.spans[self.root_id]
            span = root.start_observation(name=name)
            self.spans[run_id] = (name, span)
            ctx = self.context
            if ctx and name == "sanitize_feedback" and ctx.application:
                notes = self._redact({"interview_notes": ctx.application.interview_notes})
                root.update(input=self._redact({**notes, "position": ctx.application.position}))
                span.update(input=notes)
            if ctx and name == "evaluate_email":
                span.update(input=self._redact(ctx.draft.email_content()))
            if ctx and name == "check_application":
                fields = ("previous_decision", "decision", "feedback_status", "has_draft")
                span.update(input={key: inputs["change"][key] for key in fields})
            if ctx and name == "neutral_fallback":
                span.update(input={"revisions": inputs["revisions"], "reason": inputs["reason"]})
            if ctx and name in ("save_draft", "draft_agent"):
                span.update(input=self._redact(ctx.draft.email_content()))
            if ctx and name == "update_tracker":
                span.update(
                    input={
                        "feedback_status": inputs["change"]["feedback_status"],
                        "draft_saved": bool(inputs.get("receipt")),
                    }
                )
            if ctx and name == "generate_email":
                span.update(input=self._redact(inputs["feedback"]))
            if ctx and name == "revise_email":
                span.update(
                    input=self._redact(
                        {
                            "draft": ctx.draft.email_content(),
                            "instructions": ctx.evaluation.revision_instructions,
                        }
                    )
                )

    def _redact(self, value):
        if isinstance(value, dict):
            return {key: self._redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if not isinstance(value, str):
            return value
        row = self.context.application
        value = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "[Email]", value)
        for token in (row.first_name, row.application_id):
            value = re.sub(rf"\b{re.escape(token)}\b", "[Candidate]", value, flags=re.I)
        return value

    def _content(self, name, span, data):
        ctx = self.context
        if not ctx:
            return
        if name == "draft_agent":
            span.update(output={key: data.get(key) for key in ("outcome", "reason", "tool_calls")})
            return
        if name == "check_application" or data.get("outcome") == "skip":
            span.update(output={"outcome": data["outcome"], "reason": data["reason"]})
            return
        if not ctx.application:
            return
        notes = {"interview_notes": ctx.application.interview_notes}
        if name == "sanitize_feedback":
            result = {**data["feedback"], "flagged_notes_removed": ctx.flagged_notes}
            span.update(input=self._redact(notes), output=self._redact(result))
        elif name == "evaluate_email":
            span.update(
                input=self._redact(ctx.draft.email_content()),
                output=self._redact(ctx.evaluation.model_dump()),
            )
        elif name in ("generate_email", "revise_email", "neutral_fallback"):
            span.update(output=self._redact(ctx.draft.email_content()))
        elif name == "save_draft":
            span.update(output={"draft_saved": bool(data.get("receipt"))})
        elif name == "update_tracker":
            span.update(output={"tracker_updated": True, "feedback_status": "Draft created"})
        elif name == "candidate-feedback" and self.live and ctx.draft:
            span.update(
                input=self._redact({**notes, "position": ctx.application.position}),
                output=self._redact(
                    {
                        **ctx.draft.email_content(),
                        "outcome": data.get("outcome"),
                        "tool_calls": data.get("tool_calls", []),
                        "revisions": data.get("revisions", 0),
                    }
                ),
            )
        elif name == "candidate-feedback-demo" and data.get("receipt"):
            span.update(input=self._redact(notes), output=self._redact(ctx.draft.email_content()))

    def _score(self, span, scores):
        for name, value in scores.items():
            span.score_trace(
                name=name,
                value=value,
                data_type="NUMERIC" if name == "revision_count" else "BOOLEAN",
                metadata={"mode": self.mode} if self.mode else None,
            )

    def on_tool_start(self, serialized, input_str, *, run_id, **kwargs):
        # The nested agent graph sits between draft_agent and the tool callback.
        if not self.live:
            return
        parent = next((s for n, s in self.spans.values() if n == "draft_agent"), None)
        if parent is None:
            return
        name = serialized["name"]
        span = parent.start_observation(name=name, as_type="tool")
        self.spans[run_id] = (name, span)
        if self.trace_content:
            span.update(input={"arguments": {}})

    def on_tool_end(self, output, *, run_id, **kwargs):
        _, span = self.spans.pop(run_id, (None, None))
        if span is None:
            return
        try:
            result = output.content
            if result.startswith("{"):
                result = json.loads(result)
            if result == "needs_review" or isinstance(result, dict) and "error" in result:
                span.update(level="ERROR")
            if self.trace_content:
                span.update(output=result)
        finally:
            span.end()

    def on_tool_error(self, error, *, run_id, **kwargs):
        self.on_chain_error(error, run_id=run_id)

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        name, span = self.spans.pop(run_id, (None, None))
        if span is None:
            return
        data = outputs if isinstance(outputs, dict) else {}
        self._content(name, span, data)
        if run_id == self.root_id:
            self.context = None
        outcome = data.get("outcome")
        if run_id == self.root_id and (data.get("receipt") or outcome == "completed"):
            scores = application_scores(data)
            if data.get("used_fallback"):
                outcome = "neutral_fallback"
            elif any(data["feedback"].values()):
                outcome = "draft_saved"
            else:
                outcome = "neutral_template"
            span.update(metadata={"outcome": outcome, "revisions": data.get("revisions", 0)})
            self._score(span, scores)
        elif run_id == self.root_id and outcome == "needs_review":
            span.update(level="ERROR", metadata={"outcome": outcome})
            self._score(span, {"workflow_completed": 0})
        elif outcome in ("skip", "approved", "revise", "fallback"):
            span.update(metadata={"outcome": outcome})
        span.end()

    def on_chain_error(self, error, *, run_id, **kwargs):
        if run_id == self.root_id:
            self.context = None
        _, span = self.spans.pop(run_id, (None, None))
        if span is not None:
            if self.live and self.trace_content:
                span.update(output={"error_type": type(error).__name__})
            span.update(level="ERROR")
            if run_id == self.root_id:
                self._score(span, {"workflow_completed": 0})
            span.end()


@contextmanager
def trace_generation(name, model, parameters, messages):
    """Record one model call, with optional redacted demo content and no credentials."""
    callbacks = ensure_config().get("callbacks")
    for observer in getattr(callbacks, "handlers", ()):
        if isinstance(observer, WorkflowTrace) and callbacks.parent_run_id in observer.spans:
            break
    else:
        yield lambda *_: None
        return

    _, parent = observer.spans[callbacks.parent_run_id]
    generation = parent.start_observation(
        name=name,
        as_type="generation",
        model=model,
        model_parameters=parameters,
        input=observer._redact(messages) if observer.trace_content else None,
    )

    def finish(text, prompt_tokens, response_tokens):
        usage = {
            k: v
            for k, v in (("input", prompt_tokens), ("output", response_tokens))
            if isinstance(v, int)
        }
        generation.update(
            usage_details=usage,
            output=observer._redact(text) if observer.trace_content else None,
        )

    try:
        yield finish
    except Exception:
        generation.update(level="ERROR")
        raise
    finally:
        generation.end()


def traced_chat(client, **request):
    with trace_generation(
        "ollama.chat",
        request["model"],
        {**request["options"], "think": request["think"]},
        request["messages"],
    ) as finish:
        result = client.chat(**request)
        finish(result.message.content, result.prompt_eval_count, result.eval_count)
        return result
