"""Exercise the real decision trigger on the fictional 200-row fixture."""

import json
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import TypeAdapter

from candidate_feedback.local.drafts import LocalDraftStore
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.observability.tracing import WorkflowTrace
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.schemas import Application, Decision
from candidate_feedback.settings import Settings
from candidate_feedback.workflow.graph import FeedbackGraph
from candidate_feedback.workflow.state import FeedbackState


class Case(Application):
    source: str = "demo"
    tracker_id: str = "fictional-batch"
    new_decision: Decision
    expected_trigger: bool
    expected_feedback: Literal["both", "strengths", "growth", "blank", "flagged_only"]
    flagged: list[str]

    def application(self) -> Application:
        # Keep test labels and the future decision out of the tracker.
        return Application(**{key: getattr(self, key) for key in Application.model_fields})


def load_cases(path: Path) -> list[Case]:
    cases = TypeAdapter(list[Case]).validate_json(path.read_bytes())
    if len({c.application_id for c in cases}) != len(cases):
        raise ValueError("Duplicate batch application ID")
    return cases


def check_feedback(case: Case, state: FeedbackState) -> dict:
    """Compare coarse feedback categories and look for verbatim flagged phrases."""
    feedback = state["feedback"]
    categories = [key for key, items in feedback.items() if items]
    kind = "both" if len(categories) == 2 else next(iter(categories), "empty")
    expected = case.expected_feedback
    if expected in ("blank", "flagged_only"):
        expected = "empty"
    return {
        "expected": expected,
        "actual": "growth" if kind == "growth_areas" else kind,
        "flagged_in_feedback": any(
            phrase.casefold().rstrip(".!?") in item.casefold()
            for phrase in case.flagged
            for items in feedback.values()
            for item in items
        ),
        "revisions": state.get("revisions", 0),
        "fallback": state.get("used_fallback", False),
    }


def run_batch(
    path: Path,
    settings: Settings,
    *,
    live: bool,
    case_ids: list[str] | None = None,
    langfuse=None,
) -> int:
    cases = load_cases(path)
    if case_ids:
        selected = set(case_ids)
        cases = [case for case in cases if case.application_id in selected]
        if len(cases) != len(selected):
            raise ValueError("Unknown batch case. Use an ID from B001 to B200.")
    tracker = InMemoryTracker({c.application_id: c.application() for c in cases})
    provider = OllamaProvider(settings) if live else None
    metrics = WorkflowMetrics(len(cases))
    folder = settings.runtime_dir / f"batch-{uuid4().hex[:10]}"
    folder.mkdir(parents=True)
    if provider:
        provider.metrics = metrics
        graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(folder))
    else:
        graph = FeedbackGraph()
    print(f"Batch results in {folder}", flush=True)
    triggers = mismatches = classification_errors = flagged_leaks = 0
    with (folder / "results.jsonl").open("x", encoding="utf-8") as report:
        for i, case in enumerate(cases, 1):
            event = tracker.set_decision(case.application_id, case.new_decision)
            observer = (
                WorkflowTrace(langfuse, mode=provider.model) if langfuse and provider else None
            )
            start = perf_counter()
            result = {"id": case.application_id, "expected_trigger": case.expected_trigger}
            try:
                state = graph.run(event.model_dump(), thread_id=f"batch:{i}", observer=observer)
            except (ValueError, RuntimeError, OSError) as exc:
                # Isolate failures so a single malformed model response cannot hide later cases.
                metrics.failed += 1
                result["error"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                print(f"{case.application_id} failed: {result['error']}", flush=True)
            else:
                triggered = state["outcome"] != "skip"
                triggers += triggered
                mismatches += triggered != case.expected_trigger
                result["triggered"] = triggered
                if live:
                    metrics.record(state, perf_counter() - start)
                if live and triggered:
                    result.update(check_feedback(case, state))
                    classification_errors += result["actual"] != result["expected"]
                    flagged_leaks += result["flagged_in_feedback"]
            print(json.dumps(result), file=report, flush=True)
            if i % 10 == 0:
                print(f"{i}/{len(cases)} processed", flush=True)
    if provider:
        print(metrics.summary(provider.model))
        print(
            f"Feedback category mismatches: {classification_errors}. "
            f"Flagged text matches: {flagged_leaks}."
        )
    else:
        print(f"Triggers: {triggers}. Skips: {len(cases) - triggers - metrics.failed}.")
    print(f"Unexpected routes: {mismatches}. Errors: {metrics.failed}.")
    return int(bool(mismatches or metrics.failed or flagged_leaks))
