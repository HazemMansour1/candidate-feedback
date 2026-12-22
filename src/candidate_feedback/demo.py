"""Replay fictional tracker edits and hand-written model outputs offline."""

from pathlib import Path

from pydantic import TypeAdapter

from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.schemas import Application, SanitizedFeedback

# These are the five edits HR makes in the example, independent of the model outputs.
REJECT_IDS = {"A02", "A03", "A04", "A05", "A08"}


def load_applications(path: Path) -> dict[str, Application]:
    rows = TypeAdapter(list[Application]).validate_json(path.read_bytes())
    applications = {row.application_id: row for row in rows}
    if len(applications) != len(rows):
        raise ValueError("Duplicate application ID in the example tracker")
    return applications


def preview_demo(examples: Path) -> None:
    applications = load_applications(examples / "applications.json")
    samples = TypeAdapter(dict[str, SanitizedFeedback]).validate_json(
        (examples / "feedback.json").read_bytes()
    )
    if not REJECT_IDS.issubset(applications) or samples.keys() != REJECT_IDS:
        raise ValueError("The demo edits, applications and feedback samples do not match")

    graph = FeedbackGraph()
    eligible = 0
    print("Offline demo | Simulated edits and hand-written feedback samples")
    for app_id, row in applications.items():
        previous = row.decision
        if app_id in REJECT_IDS:
            row = row.model_copy(update={"decision": "Rejected"})
        change = row.to_decision_change(previous)
        state = graph.run(change.model_dump(), thread_id=f"demo:{app_id}")
        if state["outcome"] == "skip":
            print(f"{app_id}  SKIP      {row.decision} / {row.feedback_status}")
            continue

        eligible += 1
        feedback = samples[app_id].email_input()
        strengths = len(feedback["strengths"])
        growth = len(feedback["growth_areas"])
        detail = f"Strengths: {strengths}, growth areas: {growth}"
        if not strengths and not growth:
            detail = "Neutral template (no usable feedback)"
        print(f"{app_id}  ELIGIBLE  {detail}")
    print(f"{eligible} eligible, {len(applications) - eligible} skipped")
