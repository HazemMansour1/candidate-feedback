"""Local workflow timing and optional, selected fictional demo content."""

import os
import re
from contextlib import contextmanager
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler

from candidate_feedback.state import RunContext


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
    """One graph invocation. Only direct node calls belong in the timeline."""

    def __init__(self, client, *, trace_content=False):
        self.client = client
        self.trace_content = trace_content
        self.context: RunContext | None = None
        self.spans = {}
        self.root_id = None

    def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, name=None, metadata=None, **kwargs
    ):
        if parent_run_id is None:
            self.root_id = run_id
            name = "candidate-feedback-demo" if self.trace_content else "candidate-feedback"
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
        if not ctx or not ctx.application or data.get("outcome") == "skip":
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
        elif name in ("generate_email", "revise_email", "neutral_fallback", "save_draft"):
            span.update(output=self._redact(ctx.draft.email_content()))
        elif name == "candidate-feedback-demo" and data.get("receipt"):
            span.update(input=self._redact(notes), output=self._redact(ctx.draft.email_content()))

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        name, span = self.spans.pop(run_id, (None, None))
        if span is None:
            return
        data = outputs if isinstance(outputs, dict) else {}
        self._content(name, span, data)
        if run_id == self.root_id:
            self.context = None
        outcome = data.get("outcome")
        if run_id == self.root_id and data.get("receipt"):
            if data.get("used_fallback"):
                outcome = "neutral_fallback"
            elif any(data["feedback"].values()):
                outcome = "draft_saved"
            else:
                outcome = "neutral_template"
            span.update(metadata={"outcome": outcome, "revisions": data.get("revisions", 0)})
        elif outcome in ("skip", "approved", "revise", "fallback"):
            span.update(metadata={"outcome": outcome})
        span.end()

    def on_chain_error(self, error, *, run_id, **kwargs):
        if run_id == self.root_id:
            self.context = None
        _, span = self.spans.pop(run_id, (None, None))
        if span is not None:
            span.update(level="ERROR")
            span.end()
