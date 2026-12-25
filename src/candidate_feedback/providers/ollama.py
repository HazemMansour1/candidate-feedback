"""Local Ollama requests with Pydantic-validated responses."""

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, Field, StrictInt

from candidate_feedback.drafting import DECISION, ENCOURAGEMENT, compose_draft
from candidate_feedback.metrics import WorkflowMetrics
from candidate_feedback.schemas import EmailDraft, EmailEvaluation, SanitizedFeedback
from candidate_feedback.settings import Settings
from candidate_feedback.tracing import traced_chat

Response = TypeVar("Response", bound=BaseModel)
PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


class _CheckResponse(BaseModel):
    answer: StrictInt


class _Feedback(BaseModel, extra="forbid", str_strip_whitespace=True):
    recognition: str = Field(max_length=750)
    guidance: str = Field(max_length=750)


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
            "\nCopy complete source sentences verbatim. Never change any verb ending. "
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
        """Ask Qwen for the personalized paragraph, then apply the shared layout."""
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
        return self._write_feedback(data)

    def _write_feedback(self, data: dict) -> EmailDraft:
        instructions = (PROMPTS / "compose.txt").read_text(encoding="utf-8")
        temperature = self.settings.generate_temperature
        if "revision_instructions" in data:
            temperature = self.settings.revise_temperature
            instructions = (
                (PROMPTS / "revise.txt").read_text(encoding="utf-8") + "\n" + instructions
            )
        feedback = self.generate(
            instructions=instructions,
            prompt=json.dumps(data, ensure_ascii=False),
            schema=_Feedback,
            temperature=temperature,
        )
        recognition = feedback.recognition if data["strengths"] else ""
        guidance = feedback.guidance if data["growth_areas"] else ""
        if (data["strengths"] and not recognition) or (data["growth_areas"] and not guidance):
            raise RuntimeError("Draft omitted required feedback.")
        text = f"{recognition} {guidance}".casefold()
        if any(
            marker in text
            for marker in ("{", "}", "[", "]", "...", "…", "other candidates", DECISION.casefold())
        ) or (not data["strengths"] and "we appreciated" in text):
            raise RuntimeError(
                "Draft failed the email checks. No draft saved for this application."
            )
        return compose_draft(
            first_name=data["first_name"],
            position=data["position"],
            strengths=[recognition] if recognition else [],
            growth_areas=[guidance] if guidance else [],
        )

    @staticmethod
    def _layout_issue(draft: EmailDraft, first_name: str, position: str) -> str | None:
        neutral = compose_draft(
            first_name=first_name, position=position, strengths=[], growth_areas=[]
        )
        greeting, opening, decision, closing, signature = neutral.email_body.split("\n\n")
        parts = draft.email_body.replace("\r\n", "\n").split("\n\n")
        if draft.email_subject != neutral.email_subject or parts[:3] != [
            greeting,
            opening,
            decision,
        ]:
            return "Use the standard opening followed immediately by the decision."
        if parts[-2:] != [closing, signature]:
            return "Restore the standard closing and signature."
        if len(parts) != 6 or not parts[3].strip() or "\n" in parts[3]:
            return "Group the personalized feedback in one paragraph after the decision."
        return None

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
        if not strengths and not growth_areas:
            neutral = compose_draft(
                first_name=first_name, position=position, strengths=[], growth_areas=[]
            )
            if draft != neutral:
                return EmailEvaluation(
                    approved=False,
                    revision_instructions=["Restore the neutral email without extra claims."],
                )
            return EmailEvaluation(approved=True, revision_instructions=[])
        issue = self._layout_issue(draft, first_name, position)
        if issue:
            return EmailEvaluation(approved=False, revision_instructions=[issue])
        paragraph = self._editable_feedback(draft, growth_areas)
        if not growth_areas:
            rule = (
                "Only praise is allowed. No improvement advice or criticism. Encouragement is fine."
            )
        elif not strengths:
            rule = (
                "Growth only. Require skill advice and a plausible benefit. Any compliment "
                'fails, even before valid advice. Example: "Your accuracy impressed us. '
                'Developing your planning could help you meet deadlines." fails for '
                "the first sentence."
            )
        else:
            rule = "Require both supported praise and a relevant development topic with a benefit."
        data = {
            "first_name": first_name,
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
            "feedback": paragraph,
        }
        rubric = (PROMPTS / "evaluate.txt").read_text(encoding="utf-8")
        return self.generate(
            instructions=rubric.format(evidence_rule=rule),
            prompt=json.dumps(data, ensure_ascii=False),
            schema=EmailEvaluation,
            temperature=self.settings.evaluate_temperature,
        )

    @staticmethod
    def _editable_feedback(draft: EmailDraft, growth_areas: list[str]) -> str:
        paragraph = draft.email_body.replace("\r\n", "\n").split("\n\n")[3]
        return paragraph if growth_areas else paragraph.removesuffix(ENCOURAGEMENT)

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
        """Make one revision. A separate review decides whether it worked."""
        if evaluation.approved:
            return draft
        # If the original layout is broken, rebuild from evidence instead of editing it.
        if not (strengths or growth_areas) or self._layout_issue(draft, first_name, position):
            return self.generate_email(
                first_name=first_name,
                position=position,
                strengths=strengths,
                growth_areas=growth_areas,
            )
        data = {
            "first_name": first_name,
            "position": position,
            "strengths": strengths,
            "growth_areas": growth_areas,
            "feedback": self._editable_feedback(draft, growth_areas),
            "revision_instructions": evaluation.revision_instructions,
        }
        return self._write_feedback(data)

    def check_connection(self) -> None:
        """Exercise local inference without reading any application data."""
        result = self.generate(
            instructions="Return the answer as a JSON object with one integer field named answer.",
            prompt="What is 2 + 2?",
            schema=_CheckResponse,
        )
        if result.answer != 4:
            raise RuntimeError("Ollama responded but failed the arithmetic check.")
