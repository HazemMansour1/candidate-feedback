"""Evaluate complete fictional emails without delivery."""

import json
from collections import Counter
from pathlib import Path

from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.schemas import EmailDraft, GeneratedEmail
from candidate_feedback.workflow.drafting import format_email


def benchmark_input(case: dict) -> dict:
    """Place each original benchmark passage in a complete fictional email for review."""
    name = case.get("first_name", "Sam")
    position = case["position"]
    email = GeneratedEmail(
        subject=f"Update on your {position} interview",
        body=[
            "Thank you for taking the time to interview with us.",
            "We're sorry we won't be moving forward with your application.",
            case["feedback"],
            "We wish you all the best in your search.",
        ],
    )
    return dict(
        first_name=name,
        position=position,
        strengths=case["strengths"],
        growth_areas=case["growth_areas"],
        draft=format_email(name, email),
    )


def benchmark(path: Path, provider: OllamaProvider) -> int:
    cases = json.loads(path.read_text(encoding="utf-8"))
    print(f"Evaluating {len(cases)} cases with {provider.model}", flush=True)
    counts = Counter()
    for index, case in enumerate(cases, 1):
        if not (case["strengths"] or case["growth_areas"]) or not case["feedback"].strip():
            raise ValueError(f"Case {index} must have evidence and one unchanged paragraph.")

        label = f"{index:02} {case['category']} / {case['position']}"
        try:
            result = provider.evaluate_email(**benchmark_input(case))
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


def _review_cases(path: Path):
    """Pair each acceptable email with copies that each contain one deliberate flaw."""
    for case in json.loads(path.read_text(encoding="utf-8")):
        inputs = {k: case[k] for k in ("first_name", "position", "strengths", "growth_areas")}
        email = GeneratedEmail(subject=case["subject"], body=case["body"])
        clean = format_email(case["first_name"], email)
        yield inputs, clean, None
        for change in case["flaws"]:
            before, after = change["before"], change["after"]
            if (
                before == after
                or clean.email_subject.count(before) + clean.email_body.count(before) != 1
            ):
                raise ValueError(f"Invalid test edit for {change['issue']}")
            flawed = EmailDraft(
                email_subject=clean.email_subject.replace(before, after),
                email_body=clean.email_body.replace(before, after),
            )
            yield inputs, flawed, change["issue"]


def review_emails(path: Path, provider: OllamaProvider) -> int:
    """Review blind, revise detected flaws once, then get a fresh verdict."""
    print(f"Local full-email review with {provider.model}", flush=True)
    valid = accepted = flawed = detected = passed = errors = 0
    for inputs, draft, issue in _review_cases(path):
        label = f"{inputs['first_name']} / {issue or 'acceptable'}"
        valid += issue is None
        flawed += issue is not None
        try:
            review = provider.evaluate_email(**inputs, draft=draft)
            correct = review.approved == (issue is None)
            status = "OK" if correct else "MISS"
            print(f"{label}: {status}", *review.revision_instructions, flush=True)
            if issue is None:
                accepted += review.approved
                continue
            if review.approved:
                continue
            detected += 1
            revised = provider.revise_email(**inputs, draft=draft, evaluation=review)
            print(f"Subject: {revised.email_subject}\n\n{revised.email_body}\n", flush=True)
            result = provider.evaluate_email(**inputs, draft=revised)
            passed += result.approved
            print(
                "Recheck:",
                "PASS" if result.approved else "FAIL",
                *result.revision_instructions,
                flush=True,
            )
        except (RuntimeError, ValueError) as exc:
            print(f"{label}: ERROR {exc}", flush=True)
            errors += 1

    print(f"Acceptable emails approved: {accepted}/{valid}")
    print(f"Flawed emails flagged: {detected}/{flawed}")
    print(f"Approved after one revision: {passed}/{detected}")
    print(f"Errors: {errors}")
    return int(bool(errors) or accepted != valid or detected != flawed or passed != detected)
