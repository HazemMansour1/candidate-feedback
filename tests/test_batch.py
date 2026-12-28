import json
from collections import Counter
from pathlib import Path

import pytest

from candidate_feedback.experiments.batch import check_feedback, load_cases, run_batch
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import SanitizedFeedback
from candidate_feedback.settings import Settings

DATA = Path(__file__).resolve().parents[1] / "examples/candidates_200.json"


def test_fictional_corpus_has_expected_mix():
    cases = load_cases(DATA)
    assert len(cases) == len({c.email for c in cases}) == 200
    assert all(c.email.endswith("@example.com") for c in cases)
    eligible = [c for c in cases if c.expected_trigger]
    assert len(eligible) == 170
    assert Counter(c.expected_feedback for c in eligible) == {
        "both": 80,
        "strengths": 40,
        "growth": 40,
        "blank": 5,
        "flagged_only": 5,
    }
    assert len({c.position for c in eligible}) == 10
    assert max(len(c.interview_notes.split()) for c in eligible) >= 100
    assert any(0 < len(c.interview_notes.split()) < 6 for c in eligible)
    for case in cases:
        assert all(phrase in case.interview_notes for phrase in case.flagged)
        assert not hasattr(case.application(), "expected_feedback")


def test_actual_graph_routes_every_event_without_ollama(tmp_path):
    assert run_batch(DATA, Settings(runtime_dir=tmp_path), live=False) == 0
    report = next(tmp_path.glob("batch-*/results.jsonl"))
    rows = [json.loads(line) for line in report.read_text().splitlines()]
    assert len(rows) == 200
    assert sum(row["triggered"] for row in rows) == 170
    assert all(row["expected_trigger"] == row["triggered"] for row in rows)
    assert not list(tmp_path.rglob("*.eml"))


def test_content_check_identifies_misclassified_personal_remark():
    case = next(c for c in load_cases(DATA) if c.expected_feedback == "flagged_only")
    report = check_feedback(
        case,
        {
            "feedback": {"strengths": [], "growth_areas": [case.flagged[0].upper()]},
            "change": {},
        },
    )
    assert report["flagged_in_feedback"]
    assert report["expected"] == "empty" and report["actual"] == "growth"


def test_batch_isolates_a_failure_and_keeps_later_results(tmp_path, monkeypatch):
    first_notes = load_cases(DATA)[0].interview_notes

    def sanitize(self, *, interview_notes):
        if interview_notes == first_notes:
            raise RuntimeError("Model offline")
        return SanitizedFeedback(
            safe_strengths=[], safe_growth_areas=[], flagged_notes_removed=[interview_notes]
        )

    monkeypatch.setattr(ModelProvider, "sanitize", sanitize)
    settings = Settings(runtime_dir=tmp_path)
    assert run_batch(DATA, settings, live=True, case_ids=["B001", "B002"]) == 1
    report = next(tmp_path.glob("batch-*/results.jsonl"))
    first, second = [json.loads(line) for line in report.read_text().splitlines()]
    assert first["error"] == "Model offline"
    assert second["triggered"] and second["actual"] == "empty"
    assert [p.name for p in tmp_path.rglob("*.eml")] == ["local-B002.eml"]
    with pytest.raises(ValueError, match="Unknown batch case"):
        run_batch(DATA, settings, live=False, case_ids=["unknown"])
