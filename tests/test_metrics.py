from pathlib import Path

import pytest

from candidate_feedback.experiments.demo import preview_demo
from candidate_feedback.observability.metrics import WorkflowMetrics, application_scores
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.settings import Settings


def test_scores_only_apply_to_relevant_cases():
    assert application_scores({"outcome": "skip"}) == {}
    assert application_scores({"outcome": "eligible", "feedback": {"strengths": []}}) == {
        "workflow_completed": 1
    }
    assert application_scores(
        {"outcome": "eligible", "feedback": {"strengths": ["private"]}, "revisions": 1}
    ) == {
        "workflow_completed": 1,
        "first_pass_approved": 0,
        "revision_count": 1,
        "revision_success": 1,
        "neutral_fallback": 0,
    }


def test_rates_count_applications_not_individual_revisions():
    metrics = WorkflowMetrics(received=5)
    metrics.record({"outcome": "skip"}, 12)
    metrics.record({"outcome": "eligible", "feedback": {"strengths": []}}, 1)
    for edits, fallback in [(0, False), (2, False), (2, True)]:
        metrics.record(
            {
                "outcome": "eligible",
                "feedback": {"strengths": ["private"]},
                "revisions": edits,
                "used_fallback": fallback,
            },
            3,
        )
    report = metrics.summary("demo")
    assert "First-pass approval    1/3 (33.3%)" in report
    assert "Revision success       1/2 (50.0%)" in report
    assert "Fallback rate          1/3 (33.3%)" in report
    assert "1.33 per personalization attempt" in report
    assert "2.50s per completed application" in report
    assert "private" not in report


def test_empty_report_has_no_invented_rates():
    report = WorkflowMetrics(received=0).summary("demo")
    assert "%" not in report
    assert "N/A" in report


def test_interrupted_run_reports_progress_and_preserves_error(tmp_path, monkeypatch, capsys):
    def fail(**kwargs):
        raise RuntimeError("model failed")

    provider = OllamaProvider(Settings())
    monkeypatch.setattr(provider, "sanitize", fail)
    examples = Path(__file__).resolve().parents[1] / "examples"
    with pytest.raises(RuntimeError, match="model failed"):
        preview_demo(examples, tmp_path, ollama=provider)
    output = capsys.readouterr().out
    assert "8 received, 1 eligible, 1 skipped" in output
    assert "0 completed, 1 failed, 6 unprocessed" in output
    assert "Completion     0/1 (0.0%)" in output
    assert provider.metrics is None
