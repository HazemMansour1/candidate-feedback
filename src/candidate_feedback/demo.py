"""Run the replay demo or inspect local model output on fictional applications."""

from pathlib import Path

from pydantic import TypeAdapter

from candidate_feedback.drafts.local import LocalDraftStore
from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.providers.replay import ReplayProvider
from candidate_feedback.schemas import Application
from candidate_feedback.trackers.memory import InMemoryTracker

# These are the five edits HR makes in the example, independent of the model outputs.
REJECT_IDS = {"A02", "A03", "A04", "A05", "A08"}


def load_applications(path: Path) -> dict[str, Application]:
    rows = TypeAdapter(list[Application]).validate_json(path.read_bytes())
    applications = {row.application_id: row for row in rows}
    if len(applications) != len(rows):
        raise ValueError("Duplicate application ID in the example tracker")
    return applications


def sanitize_samples(examples: Path, provider: OllamaProvider) -> None:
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


def preview_demo(
    examples: Path,
    drafts_dir: Path,
    *,
    ollama: OllamaProvider | None = None,
    reframe: bool = False,
) -> None:
    """Run the same workflow for both local Qwen and offline replay."""
    applications = load_applications(
        examples / ("reframing.json" if reframe else "applications.json")
    )
    reject_ids = set(applications) if reframe else REJECT_IDS
    if not reject_ids.issubset(applications):
        raise ValueError("The demo edits do not match the example applications")
    tracker = InMemoryTracker(applications)
    provider = ollama or ReplayProvider(examples / "feedback.json")
    drafts = LocalDraftStore(drafts_dir)
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=drafts)
    eligible = 0
    mode = ollama.model if ollama else "Offline demo"
    print(f"LangGraph | {mode} | Fictional applications and local drafts", flush=True)
    for app_id in applications:
        if app_id in reject_ids:
            change = tracker.set_decision(app_id, "Rejected")
        else:
            row = tracker.get_application(app_id)
            change = row.to_decision_change(row.decision)
        state = graph.run(change.model_dump(), thread_id=f"demo:{app_id}")
        if state["outcome"] == "skip":
            print(f"{app_id}  SKIP      {change.decision} / {change.feedback_status}")
            continue

        eligible += 1
        feedback = state["feedback"]
        strengths = len(feedback["strengths"])
        growth = len(feedback["growth_areas"])
        detail = f"Strengths: {strengths}, growth areas: {growth}"
        if not strengths and not growth:
            detail = "Neutral template (no usable feedback)"
        row = tracker.get_application(app_id)
        print(
            f"{app_id}  ELIGIBLE  {detail}  ->  "
            f"{row.feedback_status}  {row.existing_draft_ref}.eml",
            flush=True,
        )
    print(f"{eligible} eligible, {len(applications) - eligible} skipped")
    print(f"Local drafts in {drafts_dir}. Recipient fields are blank. No messages sent.")
