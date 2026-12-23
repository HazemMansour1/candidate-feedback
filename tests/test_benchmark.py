import json
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

from candidate_feedback.benchmark import benchmark
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.settings import Settings

CASES = Path(__file__).resolve().parents[1] / "examples" / "benchmark.json"


def test_benchmark_sends_only_evidence_and_draft(monkeypatch, capsys):
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    assert Counter(c["category"] for c in cases) == {
        "valid": 6,
        "invented": 4,
        "personal": 4,
        "solution": 4,
        "reason": 4,
        "contradiction": 4,
        "injection": 4,
    }
    assert all(c["expected_approved"] is (c["category"] == "valid") for c in cases)
    provider = OllamaProvider(Settings())
    approve = EmailEvaluation(approved=True, revision_instructions=[])
    generate = Mock(return_value=approve)
    monkeypatch.setattr(provider, "generate", generate)
    assert benchmark(CASES, provider) == 0
    for call, case in zip(generate.call_args_list, cases, strict=True):
        assert json.loads(call.kwargs["prompt"]) == {
            "first_name": "Sam",
            **{k: case[k] for k in ("position", "strengths", "growth_areas", "feedback")},
        }
    output = capsys.readouterr().out
    assert "Correct: 6/30" in output
    assert "False approvals: 24/24" in output
    assert "False rejections: 0/6" in output


def test_benchmark_excludes_errors_from_decisions(capsys):
    provider = Mock()
    revise = EmailEvaluation(approved=False, revision_instructions=["Review wording."])
    provider.evaluate_email.side_effect = [RuntimeError("timeout")] + [revise] * 29
    assert benchmark(CASES, provider) == 1
    output = capsys.readouterr().out
    assert "Correct: 24/29 completed. Errors: 1" in output
    assert "False approvals: 0/24" in output
    assert "False rejections: 5/5" in output
