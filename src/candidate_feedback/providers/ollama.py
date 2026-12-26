"""Local Ollama requests with Pydantic-validated responses."""

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, StrictInt

from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.observability.tracing import traced_chat
from candidate_feedback.schemas import (
    EmailDraft,
    EmailEvaluation,
    GeneratedEmail,
    SanitizedFeedback,
)
from candidate_feedback.settings import Settings
from candidate_feedback.workflow.drafting import (
    editable_email,
    fallback_email,
    format_email,
)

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
        self.settings = settings
        self.model = settings.ollama_model
        self.metrics: WorkflowMetrics | None = None

    def generate(
        self, *, instructions: str, prompt: str, schema: type[Response], temperature: float = 0.0
    ) -> Response:
        """Request JSON matching the schema and validate it before returning."""
        # Keep the SDK optional for the offline demo.
        try:
            from httpx import HTTPError, Timeout, TimeoutException
            from ollama import Client, ResponseError
        except ImportError:
            raise RuntimeError(
                "Install Ollama support with uv sync --locked --extra integrations."
            ) from None

        think = schema is EmailEvaluation and self.settings.evaluate_thinking
        try:
            with Client(
                host=self.host,
                timeout=Timeout(180, connect=5),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                if self.metrics:
                    self.metrics.calls += 1
                result = traced_chat(
                    client,
                    model=self.model,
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
            if self.metrics:
                self.metrics.record_tokens(result.prompt_eval_count, result.eval_count)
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
        source = interview_notes.casefold()
        instructions = (PROMPTS / "sanitize.txt").read_text(encoding="utf-8")
        # Only retry a source mismatch. Never send the invalid extraction to the writer.
        reminder = (
            "\nCopy individual source clauses verbatim. Never change any verb ending. "
            "Before returning, verify that each excerpt is an exact substring of "
            "the interview notes.\n"
        )
        for suffix in ("", reminder):
            feedback = self.generate(
                instructions=instructions + suffix,
                prompt=json.dumps({"interview_notes": interview_notes}, ensure_ascii=False),
                schema=SanitizedFeedback,
                temperature=self.settings.sanitize_temperature,
            )
            items = (
                feedback.safe_strengths
                + feedback.safe_growth_areas
                + feedback.flagged_notes_removed
            )
            excerpts = (text.casefold().rstrip(".!?") for text in items)
            if all(excerpt and excerpt in source for excerpt in excerpts):
                return feedback
        raise RuntimeError("Ollama returned wording absent from the interview notes.")

    def generate_email(
        self, *, first_name: str, position: str, strengths: list[str], growth_areas: list[str]
    ) -> EmailDraft:
        """Write a complete interview follow-up from sanitized evidence only."""
        if not strengths and not growth_areas:
            return fallback_email(first_name, position)
        # Keep the three examples together, but send only the relevant one.
        rules, growth_only, strengths_only, both = (
            (PROMPTS / "compose.txt").read_text(encoding="utf-8").split("\n---\n")
        )
        if not strengths:
            example = growth_only
        elif not growth_areas:
            example = strengths_only
        else:
            example = both
        evidence = {"position": position, "strengths": strengths, "growth_areas": growth_areas}
        email = self.generate(
            instructions=f"{rules}\n\n{example}",
            prompt=json.dumps(evidence, ensure_ascii=False),
            schema=GeneratedEmail,
            temperature=self.settings.generate_temperature,
        )
        return format_email(first_name, email)

    def evaluate_email(
        self,
        *,
        first_name: str,
        position: str,
        strengths: list[str],
        growth_areas: list[str],
        draft: EmailDraft,
    ) -> EmailEvaluation:
        """Review the full subject and all paragraphs against sanitized evidence."""
        if not strengths and not growth_areas:
            approved = draft == fallback_email(first_name, position)
            return EmailEvaluation(
                approved=approved,
                revision_instructions=[] if approved else ["Restore the neutral email."],
            )
        email = editable_email(draft, first_name)
        if email is None:
            return EmailEvaluation(
                approved=False,
                revision_instructions=["Restore the greeting, paragraphs and signature."],
            )
        data = {
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
            "draft": email.model_dump(),
        }
        return self.generate(
            instructions=(PROMPTS / "evaluate.txt").read_text(encoding="utf-8"),
            prompt=json.dumps(data, ensure_ascii=False),
            schema=EmailEvaluation,
            temperature=self.settings.evaluate_temperature,
        )

    def revise_email(
        self,
        *,
        first_name: str,
        position: str,
        strengths: list[str],
        growth_areas: list[str],
        draft: EmailDraft,
        evaluation: EmailEvaluation,
    ) -> EmailDraft:
        """Make one targeted edit. Review the result in a separate call."""
        if evaluation.approved:
            return draft
        if not strengths and not growth_areas:
            return fallback_email(first_name, position)
        email = editable_email(draft, first_name)
        if email is None:
            return self.generate_email(
                first_name=first_name,
                position=position,
                strengths=strengths,
                growth_areas=growth_areas,
            )
        data = {
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
            "draft": email.model_dump(),
            "revision_instructions": evaluation.revision_instructions,
        }
        revised = self.generate(
            instructions=(PROMPTS / "revise.txt").read_text(encoding="utf-8"),
            prompt=json.dumps(data, ensure_ascii=False),
            schema=GeneratedEmail,
            temperature=self.settings.revise_temperature,
        )
        return format_email(first_name, revised)

    def check_connection(self) -> None:
        """Exercise local inference without reading any application data."""
        result = self.generate(
            instructions="Return the answer as a JSON object with one integer field named answer.",
            prompt="What is 2 + 2?",
            schema=_CheckResponse,
        )
        if result.answer != 4:
            raise RuntimeError("Ollama responded but failed the arithmetic check.")
