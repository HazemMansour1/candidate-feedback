"""Run model experiments on fictional notes and emails."""

import json
from pathlib import Path
from time import perf_counter

from pydantic import TypeAdapter

from candidate_feedback.local.drafts import LocalDraftStore
from candidate_feedback.local.tracker import InMemoryTracker
from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import Application, EmailDraft
from candidate_feedback.workflow.graph import FeedbackGraph

# These are the five edits HR makes in the example, independent of the model outputs.
REJECT_IDS = {"A02", "A03", "A04", "A05", "A08"}


def load_applications(path: Path) -> dict[str, Application]:
    rows = TypeAdapter(list[Application]).validate_json(path.read_bytes())
    applications = {row.application_id: row for row in rows}
    if len(applications) != len(rows):
        raise ValueError("Duplicate application ID in the example tracker")
    return applications


def sanitize_samples(examples: Path, provider: ModelProvider) -> None:
    """Inspect extraction on every fictional row independently of draft eligibility."""
    applications = load_applications(examples / "applications.json")
    print(
        f"Testing {provider.model} on fictional notes only. No drafts will be created.", flush=True
    )
    for app_id, row in applications.items():
        print(f"\n{app_id}", flush=True)
        feedback = provider.sanitize(row.interview_notes)
        if not row.interview_notes:
            print("  Blank notes. No model call.")
        elif not feedback.safe_strengths and not feedback.safe_growth_areas:
            print("  No usable feedback.")
        for text in feedback.safe_strengths:
            print(f"  Strength  {text}")
        for text in feedback.safe_growth_areas:
            print(f"  Growth    {text}")
        print(f"  Removed   {len(feedback.flagged_notes_removed)}")


def evaluate_samples(examples: Path, provider: ModelProvider, *, revise: bool = False) -> None:
    """Review fictional drafts and optionally try one revision per rejection."""
    cases = json.loads((examples / "emails/evaluations.json").read_text(encoding="utf-8"))
    matches = revised = approved = 0
    mode = "One revision per rejection" if revise else "Evaluation only"
    print(f"{provider.model} | Fictional drafts | {mode}", flush=True)
    for case in cases:
        evidence = {
            key: case[key] for key in ("first_name", "position", "strengths", "growth_areas")
        }
        draft = EmailDraft.model_validate(case["draft"])
        result = provider.evaluate_email(**evidence, draft=draft)
        match = result.approved == case["expected_approved"]
        matches += int(match)
        decision = "APPROVE" if result.approved else "REVISE"
        print(f"{'OK' if match else 'MISS'}  {case['label']}  {decision}", flush=True)
        for instruction in result.revision_instructions:
            print(f"  - {instruction}", flush=True)
        if not revise or result.approved:
            continue
        revised += 1
        updated = provider.revise_email(**evidence, draft=draft, evaluation=result)
        print(f"Before:\n{draft.email_body}\nAfter:\n{updated.email_body}", flush=True)
        review = provider.evaluate_email(**evidence, draft=updated)
        approved += int(review.approved)
        print("Second review:", "APPROVE" if review.approved else "REVISE", flush=True)
        for instruction in review.revision_instructions:
            print(f"  - {instruction}", flush=True)
    print(f"{matches}/{len(cases)} decisions matched expectations.")
    if revise:
        print(f"{revised} revised, {approved} approved on second review. No drafts saved.")


def preview_emails(examples: Path, provider: ModelProvider) -> None:
    """Print generated emails without evaluating, delivering or saving them."""
    path = examples / "emails/full_emails.json"
    for case in json.loads(path.read_text(encoding="utf-8")):
        draft = provider.generate_email(**case)
        print(f"Subject: {draft.email_subject}\n\n{draft.email_body}\n", flush=True)


def compose_samples(
    examples: Path, drafts_dir: Path, provider: ModelProvider, *, reframe: bool = False
) -> None:
    """Evaluate model-generated drafts locally, without calling Gmail."""
    applications = load_applications(
        examples / ("reframing.json" if reframe else "applications.json")
    )
    reject_ids = set(applications) if reframe else REJECT_IDS
    if not reject_ids.issubset(applications):
        raise ValueError("Missing sample application")
    tracker = InMemoryTracker(applications)
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=LocalDraftStore(drafts_dir))
    metrics = WorkflowMetrics(received=len(applications))
    mode = provider.model
    print(f"LangGraph | {mode} | Fictional applications and local drafts", flush=True)
    for app_id in applications:
        if app_id in reject_ids:
            change = tracker.set_decision(app_id, "Rejected")
        else:
            row = tracker.get_application(app_id)
            change = row.to_decision_change(row.decision)
        provider.metrics = metrics
        start = perf_counter()
        try:
            state = graph.run(change.model_dump(), thread_id=f"sample:{app_id}")
        except (OSError, ValueError, RuntimeError):
            metrics.failed += 1
            print(metrics.summary(mode), flush=True)
            raise
        finally:
            provider.metrics = None
        metrics.record(state, perf_counter() - start)
        if state["outcome"] == "skip":
            print(
                f"{app_id}  SKIP      {change.decision} / {change.feedback_status} "
                f"({state['reason']})"
            )
            continue

        feedback = state["feedback"]
        strengths = len(feedback["strengths"])
        growth = len(feedback["growth_areas"])
        detail = f"Strengths: {strengths}, growth areas: {growth}"
        if state.get("used_fallback"):
            detail = "Neutral fallback (repeated draft or revision limit)"
        elif not strengths and not growth:
            detail = "Neutral template (no usable feedback)"
        row = tracker.get_application(app_id)
        print(
            f"{app_id}  ELIGIBLE  {detail}  Revisions: {state.get('revisions', 0)}  ->  "
            f"{row.feedback_status}  {row.existing_draft_ref}.eml",
            flush=True,
        )
    print(metrics.summary(mode))
    print(f"\nLocal drafts in {drafts_dir}. Recipient fields are blank. No messages sent.")
