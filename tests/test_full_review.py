"""Exercise full-email review locally, outside the delivery workflow."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from candidate_feedback.experiments.benchmark import review_emails
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import EmailEvaluation, GeneratedEmail
from candidate_feedback.settings import Settings
from candidate_feedback.workflow.drafting import fallback_email, format_email

PERSON = {"first_name": "Maya", "position": "Data Analyst"}
EVIDENCE = {
    "strengths": ["Explained SQL joins clearly."],
    "growth_areas": ["Left duplicate records in the output."],
}
EMAIL = GeneratedEmail(
    subject="Thank you for your Data Analyst interview",
    body=[
        "Thanks for speaking with us. You explained SQL joins clearly.",
        "We're sorry we won't be moving forward. The final results included duplicate records.",
        "We appreciate your time and wish you well in your search.",
    ],
)
DRAFT = format_email("Maya", EMAIL)


@pytest.fixture
def provider():
    provider = ModelProvider(Settings(_env_file=None, ollama_model="qwen3:8b"))
    provider.generate = Mock()
    return provider


def test_review_and_revision_include_the_entire_email_without_the_name(provider):
    flawed = EMAIL.model_copy(update={"body": [*EMAIL.body[:2], "We guarantee another interview."]})
    draft = format_email("Maya", flawed)
    rejection = EmailEvaluation(
        approved=False, revision_instructions=["Remove the promise of another interview."]
    )
    provider.generate.side_effect = [rejection, EMAIL]
    result = provider.evaluate_email(**PERSON, **EVIDENCE, draft=draft)
    assert result == rejection
    assert provider.revise_email(**PERSON, **EVIDENCE, draft=draft, evaluation=result) == DRAFT

    review, revision = (call.kwargs for call in provider.generate.call_args_list)
    assert review["schema"] is EmailEvaluation
    assert review["temperature"] == provider.settings.evaluate_temperature
    assert revision["schema"] is GeneratedEmail
    assert revision["temperature"] == provider.settings.revise_temperature
    for request in (review, revision):
        prompt = request["prompt"]
        assert "Maya" not in prompt and "The Recruiting Team" not in prompt
        assert flawed.subject in prompt
        assert all(paragraph in prompt for paragraph in flawed.body)
        data = json.loads(prompt)
        assert data["position"] == PERSON["position"]
        assert data["strengths"] == EVIDENCE["strengths"]
        assert data["growth_areas"] == EVIDENCE["growth_areas"]
    assert (
        json.loads(revision["prompt"])["revision_instructions"] == rejection.revision_instructions
    )


def test_approved_draft_is_unchanged(provider):
    approval = EmailEvaluation(approved=True, revision_instructions=[])
    assert provider.revise_email(**PERSON, **EVIDENCE, draft=DRAFT, evaluation=approval) == DRAFT
    provider.generate.assert_not_called()


def test_no_evidence_accepts_only_the_fixed_fallback(provider):
    inputs = dict(**PERSON, strengths=[], growth_areas=[])
    fallback = fallback_email(**PERSON)
    assert provider.evaluate_email(**inputs, draft=fallback).approved
    result = provider.evaluate_email(**inputs, draft=DRAFT)
    assert not result.approved
    assert provider.revise_email(**inputs, draft=DRAFT, evaluation=result) == fallback
    provider.generate.assert_not_called()


def test_wrong_greeting_is_blocked_before_model_review(provider):
    wrong = format_email("Nora", EMAIL)
    assert not provider.evaluate_email(**PERSON, **EVIDENCE, draft=wrong).approved
    provider.generate.assert_not_called()


def test_blind_benchmark_rechecks_only_detected_flaws(provider, capsys):
    path = Path(__file__).resolve().parents[1] / "examples/emails/full_review.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    approval = EmailEvaluation(approved=True, revision_instructions=[])
    rejection = EmailEvaluation(approved=False, revision_instructions=["Fix the problem."])
    answers = []
    for case in cases:
        clean = GeneratedEmail(subject=case["subject"], body=case["body"])
        # Detect the first flaw, approve its repair, then miss the second flaw.
        answers.extend([approval, rejection, clean, approval, approval])
    provider.generate.side_effect = answers
    assert review_emails(path, provider) == 1
    output = capsys.readouterr().out
    assert "Acceptable emails approved: 5/5" in output
    assert "Flawed emails flagged: 5/10" in output
    assert "Approved after one revision: 5/5" in output
    for call in provider.generate.call_args_list:
        if call.kwargs["schema"] is EmailEvaluation:
            assert set(json.loads(call.kwargs["prompt"])) == {
                "position",
                "strengths",
                "growth_areas",
                "draft",
            }


def test_a_failed_response_does_not_stop_other_examples(provider, capsys):
    path = Path(__file__).resolve().parents[1] / "examples/emails/full_review.json"
    approved = EmailEvaluation(approved=True, revision_instructions=[])
    provider.generate.side_effect = [RuntimeError("No valid response")] + [approved] * 14
    assert review_emails(path, provider) == 1
    assert provider.generate.call_count == 15
    output = capsys.readouterr().out
    assert "Errors: 1" in output
    assert "Acceptable emails approved: 4/5" in output
