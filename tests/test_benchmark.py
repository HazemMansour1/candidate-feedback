import json
import runpy
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest

from candidate_feedback.experiments.benchmark import benchmark
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.settings import Settings

CASES = Path(__file__).resolve().parents[1] / "examples/benchmarks/benchmark.json"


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
    provider = ModelProvider(Settings())
    approve = EmailEvaluation(approved=True, revision_instructions=[])
    generate = Mock(return_value=approve)
    monkeypatch.setattr(provider, "generate", generate)
    assert benchmark(CASES, provider) == 0
    for call, case in zip(generate.call_args_list, cases, strict=True):
        data = json.loads(call.kwargs["prompt"])
        assert data.pop("draft")["body"][2] == case["feedback"]
        assert data == {k: case[k] for k in ("position", "strengths", "growth_areas")}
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


def test_extra_suites_keep_labels_and_ids_out_of_requests():
    for name, count in [("replay", 12), ("holdout", 24)]:
        provider = Mock()
        provider.evaluate_email.return_value = EmailEvaluation(
            approved=True, revision_instructions=[]
        )
        path = CASES.with_name(f"{name}.json")
        assert benchmark(path, provider) == 0
        assert provider.evaluate_email.call_count == count
        for call in provider.evaluate_email.call_args_list:
            assert set(call.kwargs) == {
                "first_name",
                "position",
                "strengths",
                "growth_areas",
                "draft",
            }


def test_thinking_study_records_success_and_errors(monkeypatch):
    langfuse = pytest.importorskip("langfuse")
    monkeypatch.setattr(langfuse, "propagate_attributes", lambda **kwargs: nullcontext())
    path = Path(__file__).resolve().parents[1] / "scripts/thinking_study.py"
    compare = runpy.run_path(str(path))["compare"]
    case = json.loads(CASES.with_name("b071.json").read_text(encoding="utf8"))[0]
    client = Mock()
    provider = Mock()
    provider.evaluate_email.side_effect = [
        EmailEvaluation(approved=True, revision_instructions=[]),
        RuntimeError("offline"),
    ]
    assert compare(client, provider, case, "B071", "test")["approved"] is True
    failed = compare(client, provider, case, "B071", "test")
    assert "approved" not in failed and failed["error"] == "offline"
