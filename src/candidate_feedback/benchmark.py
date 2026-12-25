"""Blind first-pass evaluation on fictional feedback paragraphs."""

import json
from collections import Counter
from pathlib import Path

from candidate_feedback.drafting import compose_draft
from candidate_feedback.providers.ollama import OllamaProvider


def benchmark(path: Path, provider: OllamaProvider) -> int:
    cases = json.loads(path.read_text(encoding="utf-8"))
    print(f"Evaluating {len(cases)} cases with {provider.model}", flush=True)
    counts = Counter()
    for index, case in enumerate(cases, 1):
        identity = dict(first_name=case.get("first_name", "Sam"), position=case["position"])
        # Pass the complete paragraph unchanged, without automatic encouragement.
        draft = compose_draft(**identity, strengths=[], growth_areas=[case["feedback"]])
        if not (case["strengths"] or case["growth_areas"]) or (
            draft.email_body.split("\n\n")[3] != case["feedback"]
        ):
            raise ValueError(f"Case {index} must have evidence and one unchanged paragraph.")

        label = f"{index:02} {case['category']} / {case['position']}"
        try:
            result = provider.evaluate_email(
                **identity,
                strengths=case["strengths"],
                growth_areas=case["growth_areas"],
                draft=draft,
            )
        except RuntimeError as exc:
            print(f"{label}: ERROR {exc}", flush=True)
            counts["errors"] += 1
            continue

        expected = case["expected_approved"]
        counts[expected, result.approved] += 1
        decision = "approve" if result.approved else "revise"
        status = "OK" if expected == result.approved else "MISS"
        print(f"{label}: {decision} {status}", *result.revision_instructions, flush=True)

    correct = counts[True, True] + counts[False, False]
    completed = len(cases) - counts["errors"]
    valid = counts[True, True] + counts[True, False]
    print(f"Correct: {correct}/{completed} completed. Errors: {counts['errors']}")
    print(f"False approvals: {counts[False, True]}/{completed - valid} flawed drafts")
    print(f"False rejections: {counts[True, False]}/{valid} valid drafts")
    return int(bool(counts["errors"]))
