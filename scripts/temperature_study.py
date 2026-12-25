"""Compare evaluator temperatures on fixed fictional drafts, without generating email."""

import csv
import json
from collections import defaultdict
from pathlib import Path
from random import Random
from time import perf_counter
from uuid import uuid4

from candidate_feedback.drafting import compose_draft
from candidate_feedback.metrics import WorkflowMetrics
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.settings import Settings

TEMPERATURES = (0.0, 0.1, 0.2, 0.3, 0.5, 0.7)


def run():
    cases = []
    for suite in ("benchmark", "replay", "holdout"):
        rows = json.loads(Path(f"examples/{suite}.json").read_text(encoding="utf-8"))
        for i, case in enumerate(rows, 1):
            identity = dict(first_name=case.get("first_name", "Sam"), position=case["position"])
            draft = compose_draft(**identity, strengths=[], growth_areas=[case["feedback"]])
            if draft.email_body.split("\n\n")[3] != case["feedback"]:
                raise ValueError("Benchmark must preserve the feedback paragraph")
            inputs = dict(
                **identity,
                strengths=case["strengths"],
                growth_areas=case["growth_areas"],
                draft=draft,
            )
            cases.append((suite, case.get("id", str(i)), case["expected_approved"], inputs))

    settings = Settings()
    providers = [
        OllamaProvider(Settings(evaluate_temperature=t, evaluate_thinking=False))
        for t in TEMPERATURES
    ]
    providers[0].check_connection()
    folder = settings.runtime_dir / f"temperatures-{uuid4().hex[:10]}"
    folder.mkdir(parents=True)
    print(settings.ollama_model, folder, flush=True)
    with (folder / "results.jsonl").open("x", encoding="utf-8") as report:
        for repeat in range(3):
            Random(42 + repeat).shuffle(cases)
            for i, (suite, key, expected, inputs) in enumerate(cases):
                # Rotate which temperature goes first to balance prompt cache effects.
                offset = (i + repeat) % len(providers)
                for provider in providers[offset:] + providers[:offset]:
                    metrics = WorkflowMetrics(1)
                    provider.metrics = metrics
                    row = dict(
                        model=provider.model,
                        temperature=provider.settings.evaluate_temperature,
                        repeat=repeat + 1,
                        suite=suite,
                        id=key,
                        expected=expected,
                    )
                    started = perf_counter()
                    try:
                        result = provider.evaluate_email(**inputs)
                        row.update(result.model_dump())
                    except RuntimeError as exc:
                        row["error"] = str(exc)
                    row.update(
                        seconds=round(perf_counter() - started, 4),
                        input_tokens=metrics.input_tokens,
                        output_tokens=metrics.output_tokens,
                        calls=metrics.calls,
                        reported=metrics.reported_calls,
                    )
                    print(json.dumps(row), file=report, flush=True)
                if (i + 1) % 11 == 0:
                    print(f"Round {repeat + 1} | {i + 1}/{len(cases)} cases", flush=True)
    return folder


def summarize(folder: Path):
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    summaries = []
    for t in TEMPERATURES:
        batch = [r for r in rows if r["temperature"] == t]
        valid = [r for r in batch if "approved" in r]
        verdicts = defaultdict(list)
        for r in valid:
            verdicts[r["suite"], r["id"]].append(r["approved"])
        consistent = sum(len(v) == 3 and len(set(v)) == 1 for v in verdicts.values())
        fa = sum(r["approved"] and not r["expected"] for r in valid)
        fr = sum(not r["approved"] and r["expected"] for r in valid)
        complete = sum(len(v) == 3 for v in verdicts.values())
        tokens = sum(r["input_tokens"] + r["output_tokens"] for r in batch)
        summary = dict(
            temperature=t,
            correct=len(valid) - fa - fr,
            attempted=len(batch),
            false_approvals=fa,
            false_rejections=fr,
            errors=len(batch) - len(valid),
            consistent=consistent,
            complete_cases=complete,
            mean_seconds=round(sum(r["seconds"] for r in batch) / len(batch), 3) if batch else None,
            tokens=tokens if all(r["reported"] == 1 for r in batch) else None,
        )
        summaries.append(summary)
        print(
            f"{t:.1f} | {summary['correct']}/{len(batch)} correct | "
            f"{fa} false approvals | {fr} false rejections | {summary['errors']} errors | "
            f"{consistent}/{complete} consistent | {summary['mean_seconds']}s | "
            f"{summary['tokens']} tokens"
        )
    with (folder / "summary.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    return summaries


if __name__ == "__main__":
    summarize(run())
