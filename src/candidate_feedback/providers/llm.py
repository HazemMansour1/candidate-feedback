"""Shared prompts, evidence checks and per-step model selection."""

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, StrictInt

from candidate_feedback.observability.metrics import WorkflowMetrics
from candidate_feedback.providers import gemini, ollama
from candidate_feedback.schemas import (
    EmailDraft,
    EmailEvaluation,
    GeneratedEmail,
    SanitizedFeedback,
)
from candidate_feedback.settings import LOCAL_AGENT_MODEL, STEPS, ProviderName, Settings
from candidate_feedback.workflow.drafting import (
    editable_email,
    fallback_email,
    format_email,
)

Response = TypeVar("Response", bound=BaseModel)
PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


def check_models(settings: Settings) -> None:
    """Verify only the providers required by this installation."""
    cloud = settings.cloud_steps
    if cloud:
        gemini.check_connection(settings)
        print("Gemini key accepted.")
    required = {settings.ollama_model} if set(STEPS[:-1]) - cloud else set()
    if "agent" not in cloud:
        required.add(LOCAL_AGENT_MODEL)
    if required:
        ollama.check_models(settings, required)
        print("Local models available.")


class _CheckResponse(BaseModel):
    answer: StrictInt


class ModelProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        stages = (
            settings.sanitize_provider,
            settings.generate_provider,
            settings.evaluate_provider,
            settings.revise_provider,
        )
        self.model = " + ".join(
            dict.fromkeys(
                settings.gemini_model if provider == "gemini" else settings.ollama_model
                for provider in stages
            )
        )
        self.metrics: WorkflowMetrics | None = None

    def generate(
        self,
        *,
        instructions: str,
        prompt: str,
        schema: type[Response],
        temperature: float = 0.0,
        provider: ProviderName = "qwen",
    ) -> Response:
        """Route one request. Never switch providers after a failure."""
        transport = gemini if provider == "gemini" else ollama
        return transport.generate(
            self.settings,
            self.metrics,
            instructions=instructions,
            prompt=prompt,
            schema=schema,
            temperature=temperature,
        )

    def sanitize(
        self, interview_notes: str, *, application_id: str | None = None
    ) -> SanitizedFeedback:
        """Only replay uses the application ID. Send only the notes to the selected model."""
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
                provider=self.settings.sanitize_provider,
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
        raise RuntimeError("Model returned wording absent from the interview notes.")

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
            provider=self.settings.generate_provider,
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
            provider=self.settings.evaluate_provider,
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
            provider=self.settings.revise_provider,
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
