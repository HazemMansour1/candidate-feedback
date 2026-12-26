"""Gemini REST requests. No implicit credentials, redirects or provider fallback."""

import asyncio
from typing import TypeVar

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel

from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.observability.tracing import trace_generation
from candidate_feedback.settings import Settings

Response = TypeVar("Response", bound=BaseModel)
MODELS = "https://generativelanguage.googleapis.com/v1beta/models"


def validate_key(settings: Settings) -> None:
    if not settings.gemini_api_key:
        raise ValueError("Set GEMINI_API_KEY in your private .env or environment.")
    key = settings.gemini_api_key.get_secret_value().strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Invalid GEMINI_API_KEY format. Copy only the key value.")


def _headers(settings: Settings) -> dict[str, str]:
    validate_key(settings)
    return {"x-goog-api-key": settings.gemini_api_key.get_secret_value().strip()}


def check_connection(settings: Settings) -> None:
    headers = _headers(settings)
    try:
        import httpx
    except ImportError:
        raise RuntimeError("Install the cloud extra to check Gemini.") from None

    try:
        response = httpx.get(
            MODELS,
            params={"pageSize": 1},
            headers=headers,
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        )
    except httpx.HTTPError:
        raise RuntimeError("Could not reach the Gemini API.") from None
    if response.status_code != 200:
        raise RuntimeError(f"Gemini check failed (HTTP {response.status_code}).")


def _request(settings: Settings, body: dict) -> tuple[list, dict]:
    headers = _headers(settings)
    try:
        import httpx
    except ImportError:
        raise RuntimeError("Install the cloud extra to use Gemini.") from None
    try:
        response = httpx.post(
            f"{MODELS}/{settings.gemini_model}:generateContent",
            headers=headers,
            json=body,
            timeout=httpx.Timeout(90, connect=5),
            follow_redirects=False,
            trust_env=False,
        )
    except httpx.TimeoutException:
        raise RuntimeError("Gemini timed out.") from None
    except httpx.HTTPError:
        raise RuntimeError("Could not reach the Gemini API.") from None
    if response.status_code != 200:
        raise RuntimeError(f"Gemini request failed (HTTP {response.status_code}).")
    try:
        data = response.json()
        result = data["candidates"][0]
        parts = result["content"]["parts"]
        usage = data.get("usageMetadata", {})
        if (
            result.get("finishReason") != "STOP"
            or not isinstance(parts, list)
            or not parts
            or not all(isinstance(p, dict) for p in parts)
            or not isinstance(usage, dict)
        ):
            raise ValueError
        return parts, usage
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise RuntimeError("Gemini returned a blocked or incomplete response.") from None


def generate(
    settings: Settings,
    metrics: WorkflowMetrics | None,
    *,
    instructions: str,
    prompt: str,
    schema: type[Response],
    temperature: float,
) -> Response:
    """Ask Gemini for the same structured response as the local model."""
    request = {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "responseJsonSchema": schema.model_json_schema(),
        },
    }
    with trace_generation(
        "gemini.generateContent",
        settings.gemini_model,
        {"temperature": temperature},
        [instructions, prompt],
    ) as finish:
        if metrics:
            metrics.calls += 1
        parts, usage = _request(settings, request)
        try:
            text = "".join(p["text"] for p in parts if not p.get("thought"))
            value = schema.model_validate_json(text)
        except (ValueError, TypeError, KeyError):
            raise RuntimeError("Gemini returned an invalid structured response.") from None
        inputs = usage.get("promptTokenCount")
        outputs = usage.get("candidatesTokenCount")
        if isinstance(outputs, int):
            outputs += usage.get("thoughtsTokenCount", 0)
        if metrics:
            metrics.record_tokens(inputs, outputs)
        finish(text, inputs, outputs)
        return value


class GeminiAgent:
    """Adapt Gemini function calls to the same restricted LangGraph tool loop."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def bind_tools(self, tools):
        self.declarations = [{"name": t.name, "description": t.description} for t in tools]
        return self

    async def ainvoke(self, messages):
        system, *history = messages
        contents = []
        for message in history:
            if isinstance(message, AIMessage):
                # Gemini requires the original signed parts on subsequent tool turns.
                contents.append({"role": "model", "parts": message.additional_kwargs["parts"]})
            elif isinstance(message, ToolMessage):
                reply = {"name": message.name, "response": {"result": message.content}}
                if message.tool_call_id != "local-call":
                    reply["id"] = message.tool_call_id
                contents.append({"role": "user", "parts": [{"functionResponse": reply}]})
            else:
                contents.append({"role": "user", "parts": [{"text": message.content}]})
        request = {
            "systemInstruction": {"parts": [{"text": system.content}]},
            "contents": contents,
            "tools": [{"functionDeclarations": self.declarations}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
            "generationConfig": {"temperature": 0},
        }
        parts, _ = await asyncio.to_thread(_request, self.settings, request)
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if len(calls) != 1 or not isinstance(calls[0], dict):
            return AIMessage(content="")
        call = calls[0]
        if not isinstance(call.get("name"), str) or call.get("args", {}) != {}:
            return AIMessage(content="")
        return AIMessage(
            content="",
            additional_kwargs={"parts": parts},
            tool_calls=[{"name": call["name"], "args": {}, "id": call.get("id") or "local-call"}],
        )
