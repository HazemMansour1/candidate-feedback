"""Aggregate one workflow run without retaining candidate content."""

from dataclasses import dataclass

from candidate_feedback.workflow.state import FeedbackState


def rate(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.1%})" if total else "N/A"


def application_scores(state: FeedbackState) -> dict[str, int]:
    """Only include applicable scores so their means match the terminal report."""
    if state["outcome"] == "skip":
        return {}
    scores = {"workflow_completed": 1}
    if any(state["feedback"].values()):
        edits = state.get("revisions", 0)
        fallback = state.get("used_fallback", False)
        scores["first_pass_approved"] = int(edits == 0)
        scores["revision_count"] = edits
        scores["neutral_fallback"] = int(fallback)
        if edits:
            scores["revision_success"] = int(not fallback)
    return scores


@dataclass
class WorkflowMetrics:
    received: int
    skipped: int = 0
    completed: int = 0
    failed: int = 0
    templates: int = 0
    fallbacks: int = 0
    revised: int = 0
    revisions: int = 0
    seconds: float = 0
    calls: int = 0
    reported_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def record(self, state: FeedbackState, elapsed: float) -> None:
        scores = application_scores(state)
        if not scores:
            self.skipped += 1
            return
        self.completed += 1
        self.seconds += elapsed
        if "revision_count" not in scores:
            self.templates += 1
            return
        self.revisions += scores["revision_count"]
        self.revised += 1 - scores["first_pass_approved"]
        self.fallbacks += scores["neutral_fallback"]

    def record_tokens(self, prompt: int | None, response: int | None) -> None:
        if isinstance(prompt, int) and isinstance(response, int):
            self.reported_calls += 1
            self.input_tokens += prompt
            self.output_tokens += response

    def summary(self, mode: str) -> str:
        eligible = self.completed + self.failed
        remaining = self.received - eligible - self.skipped
        reviewed = self.completed - self.templates
        avg_edits = f"{self.revisions / reviewed:.2f}" if reviewed else "N/A"
        avg_time = f"{self.seconds / self.completed:.2f}s" if self.completed else "N/A"
        total = self.input_tokens + self.output_tokens
        tokens = f"{total:,} ({self.input_tokens:,} input, {self.output_tokens:,} output)"
        if self.reported_calls < self.calls:
            tokens += f" [reported for {self.reported_calls}/{self.calls} calls]"
        return "\n".join(
            [
                f"\nCandidate feedback report | {mode}",
                f"Workflow       {self.received} received, "
                f"{eligible} eligible, {self.skipped} skipped",
                f"               {self.completed} completed, "
                f"{self.failed} failed, {remaining} unprocessed",
                f"Completion     {rate(self.completed, eligible)}",
                f"Drafts         {reviewed - self.fallbacks} personalized, "
                f"{self.templates} neutral templates, {self.fallbacks} fallbacks",
                "",
                f"First-pass approval    {rate(reviewed - self.revised, reviewed)}",
                f"Revision success       {rate(self.revised - self.fallbacks, self.revised)}",
                f"Fallback rate          {rate(self.fallbacks, reviewed)}",
                f"Avg revisions          {avg_edits} per personalization attempt",
                "",
                f"Avg processing time    {avg_time} per completed application",
                f"LLM calls              {self.calls}",
                f"Tokens                 {tokens}",
            ]
        )
