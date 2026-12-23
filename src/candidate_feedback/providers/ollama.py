"""Local Ollama requests with Pydantic-validated responses."""

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, StrictInt

from candidate_feedback.drafting import compose_draft
from candidate_feedback.schemas import EmailDraft, EmailEvaluation, SanitizedFeedback
from candidate_feedback.settings import Settings

Response = TypeVar("Response", bound=BaseModel)
PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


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

    def sanitize(
        self, interview_notes: str, *, application_id: str | None = None
    ) -> SanitizedFeedback:
        """Only replay uses the application ID. Send only the notes to Ollama."""
        if not interview_notes.strip():
            return SanitizedFeedback(
                safe_strengths=[], safe_growth_areas=[], flagged_notes_removed=[]
            )
        feedback = self.generate(
            instructions=(PROMPTS / "sanitize.txt").read_text(encoding="utf-8"),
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
        # Fall back to a neutral draft if the model misclassifies a known personal remark.
        for item in feedback.safe_strengths + feedback.safe_growth_areas:
            normalized = " ".join(item.casefold().split())
            if any(term in normalized for term in ("eye contact", "too old", "too quiet")):
                return SanitizedFeedback(
                    safe_strengths=[],
                    safe_growth_areas=[],
                    flagged_notes_removed=[*feedback.flagged_notes_removed, item][:100],
                )
        return feedback

    def generate_email(
        self, *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
    ) -> EmailDraft:
        """Write the complete email from the approved observations in a fresh chat."""
        if not strengths and not growth_areas:
            return compose_draft(
                first_name=first_name, position=position, strengths=[], growth_areas=[]
            )

        data = {
            "first_name": first_name,
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
        }
        # Show Qwen only the paragraph types supported by the notes.
        paragraphs = []
        if strengths:
            paragraphs.append(
                "We appreciated your ability to {demonstrated skill in plain language}."
                if growth_areas
                else "We appreciated your {transferable professional skill without jargon}."
            )
        if growth_areas:
            paragraphs.append(
                "Further developing your {skill area} could help you {professional benefit} "
                "and prepare you for similar roles in the future."
            )
        prompt = (PROMPTS / "compose.txt").read_text(encoding="utf-8")
        draft = self.generate(
            instructions=prompt.replace("{feedback_paragraphs}", "\n\n".join(paragraphs)),
            prompt=json.dumps(data, ensure_ascii=False),
            schema=EmailDraft,
        )
        body = draft.email_body.replace("\r\n", "\n").replace("’", "'")
        decision = "We've decided not to move forward with your application."
        if (
            draft.email_subject != f"Your {position} application"
            or not body.startswith(f"Hi {first_name},\n")
            or f"for the {position} role." not in body
            or body.count(decision) != 1
            or not body.endswith("\nBest,\nThe recruiting team")
            or (not strengths and "we appreciated" in body.casefold())
            or any(
                marker in body.casefold()
                for marker in ("{", "}", "[", "]", "...", "…", "other candidates")
            )
        ):
            raise RuntimeError(
                "Draft failed the email checks. No draft saved for this application."
            )
        return draft

    def evaluate_email(
        self,
        *,
        first_name: str,
        position: str,
        strengths: list[str],
        growth_areas: list[str],
        draft: EmailDraft,
    ) -> EmailEvaluation:
        """Review a draft in a fresh chat using only the writer's evidence."""
        data = {
            "first_name": first_name,
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
            "draft": draft.model_dump(),
        }
        return self.generate(
            instructions=(PROMPTS / "evaluate.txt").read_text(encoding="utf-8"),
            prompt=json.dumps(data, ensure_ascii=False),
            schema=EmailEvaluation,
        )

    def check_connection(self) -> None:
        """Exercise local inference without reading any application data."""
        result = self.generate(
            instructions="Return the answer as a JSON object with one integer field named answer.",
            prompt="What is 2 + 2?",
            schema=_CheckResponse,
        )
        if result.answer != 4:
            raise RuntimeError("Ollama responded but failed the arithmetic check.")
