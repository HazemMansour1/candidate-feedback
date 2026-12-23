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


def compose_samples(
    examples: Path, provider: OllamaProvider, drafts_dir: Path, *, reframe: bool = False
) -> None:
    """Try the two model calls on fictional rejections without touching replay drafts."""
    applications = load_applications(
        examples / ("reframing.json" if reframe else "applications.json")
    )
    reject_ids = set(applications) if reframe else REJECT_IDS
    if not reject_ids.issubset(applications):
        raise ValueError("The demo edits do not match the example applications")
    tracker = InMemoryTracker(applications)
    graph = FeedbackGraph()
    drafts = LocalDraftStore(drafts_dir)
    print(f"Fictional applications | {provider.model} | Local drafts only", flush=True)
    for app_id in sorted(reject_ids):
        change = tracker.set_decision(app_id, "Rejected")
        state = graph.run(change.model_dump(), thread_id=f"sample:{app_id}")
        if state["outcome"] == "skip":
            continue
        row = tracker.get_application(app_id)
        feedback = provider.sanitize(row.interview_notes)
        draft = provider.generate_email(
            first_name=row.first_name, position=row.position, **feedback.email_input()
        )
        receipt = drafts.save(app_id, draft)
        source = (
            "Model" if feedback.safe_strengths or feedback.safe_growth_areas else "Neutral template"
        )
        print(f"{app_id}  {source}  ->  {receipt.draft_id}.eml", flush=True)
    print(f"Drafts in {drafts_dir}. Recipient fields are blank. No messages sent.")


def preview_demo(examples: Path, drafts_dir: Path) -> None:
    applications = load_applications(examples / "applications.json")
    if not REJECT_IDS.issubset(applications):
        raise ValueError("The demo edits do not match the example applications")

    tracker = InMemoryTracker(applications)
    provider = ReplayProvider(examples / "feedback.json")
    drafts = LocalDraftStore(drafts_dir)
    graph = FeedbackGraph(tracker=tracker, provider=provider, drafts=drafts)
    eligible = 0
    print("Offline demo | Simulated edits and hand-written feedback samples")
    for app_id in applications:
        if app_id in REJECT_IDS:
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
        print(f"{app_id}  ELIGIBLE  {detail}  ->  {state['receipt']['draft_id']}.eml")
    print(f"{eligible} eligible, {len(applications) - eligible} skipped")
    print(f"Local drafts in {drafts_dir}. Recipient fields are blank. No messages sent.")
