"""Local Ollama transport for structured requests."""

from typing import TypeVar

import httpx
from pydantic import BaseModel

from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.observability.tracing import traced_chat
from candidate_feedback.schemas import EmailEvaluation
from candidate_feedback.settings import Settings

Response = TypeVar("Response", bound=BaseModel)


def check_models(settings: Settings, required: set[str]) -> None:
    """Check the local model list without making an inference request."""
    try:
        url = str(settings.ollama_host).rstrip("/") + "/api/tags"
        response = httpx.get(url, trust_env=False, timeout=5)
        response.raise_for_status()
        models = {item["name"] for item in response.json()["models"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise RuntimeError("Could not list local models. Start Ollama and retry.") from None
    if required - models:
        raise RuntimeError("Missing Ollama models: " + ", ".join(sorted(required - models)))


def generate(
    settings: Settings,
    metrics: WorkflowMetrics | None,
    *,
    instructions: str,
    prompt: str,
    schema: type[Response],
    temperature: float = 0.0,
) -> Response:
    """Request JSON matching the schema and validate it before returning."""
    # Gemini-only installations do not need the Ollama SDK.
    try:
        from ollama import Client, ResponseError
    except ImportError:
        raise RuntimeError(
            "Install Ollama support with uv sync --locked --extra integrations."
        ) from None

    think = schema is EmailEvaluation and settings.evaluate_thinking
    try:
        with Client(
            host=str(settings.ollama_host).rstrip("/"),
            timeout=httpx.Timeout(180, connect=5),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            if metrics:
                metrics.calls += 1
            result = traced_chat(
                client,
                model=settings.ollama_model,
                messages=[
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": prompt},
                ],
                format=schema.model_json_schema(),
                stream=False,
                think=think,
                options={
                    "temperature": temperature,
                    "num_ctx": 4096,
                    "num_predict": 3072 if think else 512,
                },
            )
        if metrics:
            metrics.record_tokens(result.prompt_eval_count, result.eval_count)
        return schema.model_validate_json(result.message.content or "")
    except ResponseError as exc:
        if exc.status_code == 404:
            raise RuntimeError(
                f"Model {settings.ollama_model} not found. Check ollama list."
            ) from None
        raise RuntimeError(f"Ollama request failed (HTTP {exc.status_code}).") from None
    except httpx.TimeoutException:
        raise RuntimeError("Ollama timed out. Check model loading with ollama ps.") from None
    except (ConnectionError, httpx.HTTPError):
        raise RuntimeError("Cannot reach Ollama. Start Ollama or run ollama serve.") from None
    except ValueError:
        raise RuntimeError("Ollama returned an invalid structured response.") from None
