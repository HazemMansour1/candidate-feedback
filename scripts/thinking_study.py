"""Run the fixed fictional evaluator cases in both modes with local Langfuse."""

import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from langfuse import propagate_attributes

from candidate_feedback.drafting import compose_draft
from candidate_feedback.metrics import WorkflowMetrics
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.settings import Settings
from candidate_feedback.tracing import local_tracing


def compare(client, provider, case, key, session):
    enabled = provider.settings.evaluate_thinking
    mode = "on" if enabled else "off"
    identity = dict(first_name=case.get("first_name", "Sam"), position=case["position"])
    draft = compose_draft(**identity, strengths=[], growth_areas=[case["feedback"]])
    assert draft.email_body.split("\n\n")[3] == case["feedback"]
    metrics = WorkflowMetrics(1)
    provider.metrics = metrics
    expected = case["expected_approved"]
    evidence = {k: case[k] for k in ("position", "strengths", "growth_areas", "feedback")}
    with propagate_attributes(
        session_id=session,
        trace_name=f"{key} | thinking {mode}",
        tags=["thinking-study", session, f"thinking-{mode}"],
    ):
        span = client.start_observation(
            name="evaluate_email",
            as_type="generation",
            model=provider.model,
            input=evidence,
            model_parameters={
                "think": enabled,
                "temperature": 0.0,
                "num_predict": 3072 if enabled else 512,
                "num_ctx": 4096,
            },
        )
        row = dict(case=key, thinking=enabled, expected=expected, trace=span.trace_id)
        start = perf_counter()
        try:
            result = provider.evaluate_email(
                **identity,
                draft=draft,
                strengths=case["strengths"],
                growth_areas=case["growth_areas"],
            )
            row.update(result.model_dump())
        except RuntimeError as exc:
            row["error"] = str(exc)
        elapsed = perf_counter() - start
        row.update(
            seconds=round(elapsed, 4),
            input_tokens=metrics.input_tokens,
            output_tokens=metrics.output_tokens,
        )
        span.update(
            output=result.model_dump() if "approved" in row else {"error": row["error"]},
            usage_details={"input": metrics.input_tokens, "output": metrics.output_tokens},
            metadata={"expected_approval": expected, "example": key},
            level="ERROR" if "error" in row else "DEFAULT",
        )
        span.score_trace(
            name="verdict_correct", value=int(row.get("approved") == expected), data_type="BOOLEAN"
        )
        if "approved" in row:
            span.score_trace(name="draft_approved", value=int(row["approved"]), data_type="BOOLEAN")
        span.end()
        return row


def main():
    session = f"qwen8b-thinking-{uuid4().hex[:8]}"
    folder = Settings().runtime_dir / session
    folder.mkdir(parents=True)
    providers = [
        OllamaProvider(
            Settings(
                ollama_model="qwen3:8b",
                ollama_host="http://127.0.0.1:11434",
                evaluate_temperature=0.0,
                evaluate_thinking=mode,
            )
        )
        for mode in [False, True]
    ]
    print(folder, flush=True)
    cases = []
    for suite in ("b071", "benchmark", "replay", "holdout"):
        for i, case in enumerate(
            json.loads(Path(f"examples/{suite}.json").read_text(encoding="utf8")), 1
        ):
            cases.append((str(case.get("id", f"{suite}-{i:02}")), case))
    with local_tracing(True) as client, (folder / "results.jsonl").open("x", encoding="utf8") as f:
        if not client.auth_check():
            raise RuntimeError("Check local Langfuse credentials")
        providers[0].check_connection()
        for i, (key, case) in enumerate(cases):
            for provider in providers[:: 1 if i % 2 == 0 else -1]:
                row = compare(client, provider, case, key, session)
                print(json.dumps(row), file=f, flush=True)
                if "error" in row:
                    print(key, row["error"], flush=True)
            if i % 5 == 0 or i == len(cases) - 1:
                client.flush()
                print(f"{i + 1}/{len(cases)} pairs", flush=True)
    return folder


def summarize(folder):
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    for enabled in (False, True):
        group = [r for r in rows if r["thinking"] == enabled]
        completed = [r for r in group if "approved" in r]
        wrong_approvals = sum(r["approved"] and not r["expected"] for r in completed)
        wrong_rejections = sum(not r["approved"] and r["expected"] for r in completed)
        correct = len(completed) - wrong_approvals - wrong_rejections
        seconds = sum(r["seconds"] for r in group)
        tokens = sum(r["input_tokens"] + r["output_tokens"] for r in group)
        print(
            f"Thinking {enabled} | {correct}/{len(group)} correct | "
            f"{wrong_approvals} false approvals | {wrong_rejections} false rejections | "
            f"{len(group) - len(completed)} errors | {seconds / len(group):.2f}s | {tokens} tokens"
        )


if __name__ == "__main__":
    summarize(main())
