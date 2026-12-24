"""A temporary copy of the application tracker for offline runs."""

from candidate_feedback.schemas import Application, Decision, DecisionChange, DraftReceipt


class InMemoryTracker:
    """Keep edits local to this instance. Start a new instance to reset the demo."""

    def __init__(self, applications: dict[str, Application]):
        self._rows: dict[str, Application] = {}
        for app_id, row in applications.items():
            if app_id != row.application_id:
                raise ValueError("Tracker key must match the application ID")
            self._rows[app_id] = row.model_copy()

    def get_application(self, application_id: str) -> Application:
        """Return a snapshot so callers cannot edit the stored row by accident."""
        if application_id not in self._rows:
            raise ValueError("Unknown application ID")
        return self._rows[application_id].model_copy()

    def set_decision(self, application_id: str, decision: Decision) -> DecisionChange:
        """Capture the previous decision and validate the event before saving the edit."""
        row = self.get_application(application_id)
        previous = row.decision
        row.decision = decision
        change = row.to_decision_change(previous)
        self._rows[application_id] = row
        return change

    def record_draft(
        self, application_id: str, receipt: DraftReceipt, *, expected: Application | None = None
    ) -> None:
        """Record a confirmed draft without overwriting a newer tracker update."""
        row = self.get_application(application_id)
        if row.feedback_status == "Draft created" and row.existing_draft_ref == receipt.draft_id:
            return
        if (
            (expected is not None and row != expected)
            or row.decision != "Rejected"
            or row.feedback_status != "Not started"
            or row.existing_draft_ref is not None
        ):
            raise RuntimeError("Draft saved, but the application changed. Tracker left unchanged.")

        row.feedback_status = "Draft created"
        row.existing_draft_ref = receipt.draft_id
        self._rows[application_id] = row
