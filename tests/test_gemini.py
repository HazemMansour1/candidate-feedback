"""Test provider selection and Gemini requests without contacting either service."""

import json
import sys
from itertools import product
from unittest.mock import Mock

import pytest

from candidate_feedback.cli import main
from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.providers import ollama
from candidate_feedback.providers.gemini import check_connection
from candidate_feedback.providers.llm import ModelProvider
from candidate_feedback.schemas import EmailEvaluation, GeneratedEmail, SanitizedFeedback
from candidate_feedback.settings import Settings

httpx = pytest.importorskip("httpx")


def test_missing_key_never_calls_google(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    get = Mock()
    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        check_connection(Settings(_env_file=None))
    get.assert_not_called()


def test_key_is_private_and_env_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=example-only", encoding="utf8")
    settings = Settings()
    assert settings.gemini_api_key.get_secret_value() == "example-only"
    assert "example-only" not in repr(settings) + settings.model_dump_json()
    assert "gemini_api_key" not in settings.model_dump()
    monkeypatch.setenv("GEMINI_API_KEY", "env-only")
    assert Settings().gemini_api_key.get_secret_value() == "env-only"


@pytest.mark.parametrize("status", [200, 403])
def test_key_check_only_lists_models(status, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fictional-key")
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "check", "--gemini"])
    get = Mock(return_value=httpx.Response(status, text="fictional-key"))
    monkeypatch.setattr(httpx, "get", get)
    assert main() == int(status != 200)
    get.assert_called_once_with(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"pageSize": 1},
        headers={"x-goog-api-key": "fictional-key"},
        timeout=15,
        follow_redirects=False,
        trust_env=False,
    )
    output = capsys.readouterr()
    assert "fictional-key" not in output.out + output.err


def response(value):
    return httpx.Response(
        200,
        json={
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "private reasoning"},
                            {"text": json.dumps(value)},
                        ]
                    },
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 10,
                "candidatesTokenCount": 5,
                "thoughtsTokenCount": 1,
            },
        },
    )


@pytest.mark.parametrize("choices", list(product(["qwen", "gemini"], repeat=4)))
def test_per_step_routing(tmp_path, monkeypatch, choices):
    stages = ("SANITIZE", "GENERATE", "EVALUATE", "REVISE")
    dotenv = tmp_path / ".env"
    lines = ["GEMINI_API_KEY=fake-key"]
    for step, choice in zip(stages, choices, strict=True):
        monkeypatch.delenv(f"FEEDBACK_{step}_PROVIDER", raising=False)
        lines.append(f"FEEDBACK_{step}_PROVIDER={choice}")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    dotenv.write_text("\n".join(lines), encoding="utf8")
    provider = ModelProvider(Settings(_env_file=dotenv))
    provider.metrics = WorkflowMetrics(1)
    outputs = [
        {
            "safe_strengths": ["Clear report."],
            "safe_growth_areas": [],
            "flagged_notes_removed": ["Personal remark."],
        },
        {"subject": "Analyst interview", "body": ["Thank you.", "We're declining.", "Take care."]},
        {"approved": False, "revision_instructions": ["Include the supported strength."]},
        {
            "subject": "Analyst interview",
            "body": ["We valued your clear report.", "We're declining.", "Take care."],
        },
    ]
    routes = []

    def post(url, **kwargs):
        assert url.endswith(f"/{provider.settings.gemini_model}:generateContent")
        assert kwargs["headers"] == {"x-goog-api-key": "fake-key"}
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        payload = kwargs["json"]
        assert "fake-key" not in str(payload)
        assert "Alex" not in str(payload) and "A098" not in str(payload)
        if routes:
            assert "Personal remark." not in str(payload)
        config = payload["generationConfig"]
        index = len(routes)
        schema = (SanitizedFeedback, GeneratedEmail, EmailEvaluation, GeneratedEmail)[index]
        assert config["responseJsonSchema"] == schema.model_json_schema()
        routes.append("gemini")
        return response(outputs[index])

    def local(*args, **kwargs):
        result = kwargs["schema"].model_validate(outputs[len(routes)])
        routes.append("qwen")
        return result

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(ollama, "generate", local)
    safe = provider.sanitize("Clear report. Personal remark.", application_id="A098")
    inputs = dict(first_name="Alex", position="Analyst", **safe.email_input())
    draft = provider.generate_email(**inputs)
    verdict = provider.evaluate_email(**inputs, draft=draft)
    revised = provider.revise_email(**inputs, draft=draft, evaluation=verdict)
    assert "Hi Alex," in revised.email_body and "clear report" in revised.email_body
    assert routes == list(choices)
    assert provider.metrics.calls == routes.count("gemini")
    assert provider.metrics.input_tokens == 10 * routes.count("gemini")
    assert provider.metrics.output_tokens == 6 * routes.count("gemini")


@pytest.mark.parametrize("failure", ["missing", "quota", "invalid", "timeout"])
def test_cloud_failure_never_falls_back_or_exposes_input(monkeypatch, failure):
    monkeypatch.setenv("GEMINI_API_KEY", "" if failure == "missing" else "fake-key")
    client = Mock(
        return_value=httpx.Response(429, text="private")
        if failure == "quota"
        else response({"wrong": "private"})
    )
    if failure == "timeout":
        client.side_effect = httpx.ReadTimeout("private")
    monkeypatch.setattr(httpx, "post", client)
    local = Mock()
    monkeypatch.setattr(ollama, "generate", local)
    provider = ModelProvider(Settings(_env_file=None, sanitize_provider="gemini"))
    with pytest.raises((ValueError, RuntimeError)) as error:
        provider.sanitize("private notes")
    assert "private notes" not in str(error.value) and "fake-key" not in str(error.value)
    assert client.call_count == int(failure != "missing")
    local.assert_not_called()


def test_local_override_and_invalid_configuration(monkeypatch):
    for name in ["SANITIZE", "GENERATE", "EVALUATE", "REVISE", "AGENT"]:
        monkeypatch.setenv(f"FEEDBACK_{name}_PROVIDER", "gemini")
    settings = Settings(_env_file=None).local_only()
    assert settings.agent_provider == "qwen"
    assert ModelProvider(settings).model == settings.ollama_model
    monkeypatch.setenv("FEEDBACK_AGENT_PROVIDER", "misspelled")
    with pytest.raises(ValueError, match="agent_provider"):
        Settings(_env_file=None)


@pytest.mark.parametrize("flag,expected", [("--models", "gemini"), ("--ollama", "qwen")])
def test_demo_cloud_selection_requires_models_flag(flag, expected, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FEEDBACK_EVALUATE_PROVIDER", "gemini")
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "demo", flag])
    preview = Mock()
    monkeypatch.setattr("candidate_feedback.cli.preview_demo", preview)
    assert main() == 0
    assert preview.call_args.kwargs["models"].settings.evaluate_provider == expected
