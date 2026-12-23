"""Local Ollama requests with Pydantic-validated responses."""

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, StrictInt

from candidate_feedback.schemas import SanitizedFeedback
from candidate_feedback.settings import Settings

Response = TypeVar("Response", bound=BaseModel)
SANITIZE_PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "sanitize.txt"


class _CheckResponse(BaseModel):
    answer: StrictInt


class OllamaProvider:
    def __init__(self, settings: Settings):
        host = settings.ollama_host
        if host.host not in {"127.0.0.1", "localhost", "[::1]"}:
            raise ValueError("Use a local loopback address for FEEDBACK_OLLAMA_HOST.")
        self.host = str(host).rstrip("/")
        self.model = settings.ollama_model

    def generate(self, *, instructions: str, prompt: str, schema: type[Response]) -> Response:
        """Request JSON matching the schema and validate it before returning."""
        # Keep the SDK optional for the offline demo.
        try:
            from httpx import HTTPError, Timeout, TimeoutException
            from ollama import Client, ResponseError
        except ImportError:
            raise RuntimeError(
                "Install Ollama support with uv sync --locked --extra integrations."
            ) from None

        try:
            with Client(
                host=self.host,
                timeout=Timeout(180, connect=5),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                result = client.chat(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": prompt},
                    ],
                    format=schema.model_json_schema(),
                    stream=False,
                    think=False,
                    options={"temperature": 0, "num_ctx": 4096, "num_predict": 512},
                )
            return schema.model_validate_json(result.message.content or "")
        except ResponseError as exc:
            if exc.status_code == 404:
                raise RuntimeError(f"Model {self.model} not found. Check ollama list.") from None
            raise RuntimeError(f"Ollama request failed (HTTP {exc.status_code}).") from None
        except TimeoutException:
            raise RuntimeError("Ollama timed out. Check model loading with ollama ps.") from None
        except (ConnectionError, HTTPError):
            raise RuntimeError("Cannot reach Ollama. Start Ollama or run ollama serve.") from None
        except ValueError:
            raise RuntimeError("Ollama returned an invalid structured response.") from None

    def sanitize(self, interview_notes: str) -> SanitizedFeedback:
        """Extract observations locally. Blank notes need no model call."""
        if not interview_notes.strip():
            return SanitizedFeedback(
                safe_strengths=[], safe_growth_areas=[], flagged_notes_removed=[]
            )
        feedback = self.generate(
            instructions=SANITIZE_PROMPT.read_text(encoding="utf-8"),
            prompt=json.dumps({"interview_notes": interview_notes}, ensure_ascii=False),
            schema=SanitizedFeedback,
        )
        # This step extracts evidence. Rewriting it belongs to the email writer.
        source = interview_notes.casefold()
        for text in (
            feedback.safe_strengths + feedback.safe_growth_areas + feedback.flagged_notes_removed
        ):
            excerpt = text.casefold().rstrip(".!?")
            if not excerpt or excerpt not in source:
                raise RuntimeError("Ollama returned wording absent from the interview notes.")
        return feedback

    def check_connection(self) -> None:
        """Exercise local inference without reading any application data."""
        result = self.generate(
            instructions="Return the answer as a JSON object with one integer field named answer.",
            prompt="What is 2 + 2?",
            schema=_CheckResponse,
        )
        if result.answer != 4:
            raise RuntimeError("Ollama responded but failed the arithmetic check.")
