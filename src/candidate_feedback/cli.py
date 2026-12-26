"""Run the offline demo and verify local services."""

import argparse
import asyncio
import json
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.experiments.batch import run_batch
from candidate_feedback.experiments.benchmark import benchmark, review_emails
from candidate_feedback.experiments.demo import evaluate_samples, preview_demo, sanitize_samples
from candidate_feedback.observability.tracing import local_tracing
from candidate_feedback.providers.ollama import OllamaProvider
from candidate_feedback.schemas import DecisionChange
from candidate_feedback.settings import Settings
from candidate_feedback.workflow.graph import FeedbackGraph


def check_environment(settings: Settings) -> None:
    """Reload a checkpoint from a new connection. Never open a live workflow database."""
    event = DecisionChange(
        application_id="demo-setup",
        previous_decision="Interviewing",
        decision="Rejected",
        feedback_status="Not started",
        has_draft=False,
    )
    thread_id = "setup-check"
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=settings.runtime_dir) as tmp:
        path = str(Path(tmp) / "check.sqlite")
        with SqliteSaver.from_conn_string(path) as saver:
            result = FeedbackGraph(saver).run(event.model_dump(), thread_id=thread_id)
        with SqliteSaver.from_conn_string(path) as saver:
            restored = FeedbackGraph(saver).snapshot(thread_id)
        if result.get("outcome") != "eligible" or restored.values != result or restored.next:
            raise RuntimeError("The completed graph state could not be restored.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("google-tools", help="List Gmail and Sheets MCP tools without calling them")
    live = commands.add_parser("google-run", help="Prepare one unsent Gmail draft from Sheets")
    live.add_argument("spreadsheet_id")
    live.add_argument("application_id")
    google = commands.add_parser("google-auth", help="Check local Google OAuth configuration")
    google.add_argument("--login", action="store_true", help="Sign in and store a refresh token")
    check = commands.add_parser("check", help="Verify the environment and SQLite recovery")
    check.add_argument("--ollama", action="store_true", help="Also test the local Ollama model")
    check.add_argument(
        "--gemini", action="store_true", help="Verify the Gemini key with a model-list request"
    )
    demo = commands.add_parser("demo", help="Run the LangGraph workflow on fictional applications")
    demo.add_argument(
        "--diagram", action="store_true", help="Render docs/workflow.png via Mermaid.ink"
    )
    demo.add_argument("--langfuse", action="store_true", help="Trace workflow steps locally")
    demo.add_argument(
        "--trace-content", action="store_true", help="Store fictional notes and drafts in Langfuse"
    )
    demo.add_argument("--ollama", action="store_true", help="Use local Ollama for the workflow")
    commands.add_parser("sanitize-samples", help="Test local Ollama on fictional interview notes")
    review = commands.add_parser(
        "benchmark", help="Score the local evaluator on fictional feedback"
    )
    review.add_argument("--suite", choices=["benchmark", "replay", "holdout"], default="benchmark")
    batch = commands.add_parser("batch", help="Check 200 fictional decision changes")
    batch.add_argument("--ollama", action="store_true", help="Run the full drafting workflow")
    batch.add_argument("--case", action="append", help="Run one fictional ID, repeat for more")
    batch.add_argument("--langfuse", action="store_true", help="Trace live workflow metrics")
    commands.add_parser("evaluate-samples", help="Review fixed fictional drafts with Ollama")
    commands.add_parser("revise-samples", help="Revise rejected examples once and review again")
    writer = commands.add_parser(
        "preview-emails", help="Print four full emails without evaluation or delivery"
    )
    writer.add_argument("--model", default="qwen3:8b", help="Local Ollama model")
    full_review = commands.add_parser(
        "review-emails", help="Review and repair fictional emails locally without delivery"
    )
    full_review.add_argument("--model", default="qwen3:8b", help="Local Ollama model")
    compose = commands.add_parser("compose-samples", help="Write local sample drafts with Ollama")
    compose.add_argument(
        "--reframe", action="store_true", help="Try personal comments and blunt task feedback"
    )
    preview = commands.add_parser("preview", help="Check one synthetic decision change")
    preview.add_argument("event", type=Path, help="Path to a JSON event in examples/")
    args = parser.parse_args()
    if args.command == "demo" and args.trace_content and not args.langfuse:
        parser.error("--trace-content requires --langfuse")

    try:
        if args.command == "google-run":
            from candidate_feedback.google_workspace.workflow import run_live

            result = asyncio.run(run_live(args.spreadsheet_id, args.application_id))
            print(result["outcome"].upper(), result["reason"])
            if result.get("tool_calls"):
                print(" -> ".join(result["tool_calls"]))
                print(
                    "Revisions",
                    result.get("revisions", 0),
                    "Neutral fallback",
                    result.get("used_fallback", False),
                )
            return int(result["outcome"] == "needs_review")
        if args.command == "google-tools":
            from candidate_feedback.google_workspace.mcp import discover

            asyncio.run(discover())
            return 0
        if args.command == "google-auth":
            from candidate_feedback.google_workspace.auth import configure_google

            configure_google(login=args.login)
            return 0
        if args.command == "check":
            settings = Settings()
            check_environment(settings)
            print(f"OK  LangGraph {version('langgraph')} and Pydantic {version('pydantic')}")
            print("OK  SQLite checkpoint restored after reopening the database")
            if args.gemini:
                from candidate_feedback.providers.gemini import check_connection

                check_connection(settings)
                print("OK  Gemini key accepted. No interview data sent.")
            if args.ollama:
                provider = OllamaProvider(settings)
                print(
                    f"Checking {provider.model} locally. The first load may take a few minutes.",
                    flush=True,
                )
                provider.check_connection()
                print(f"OK  Ollama {provider.model} returned a validated JSON response")
        elif args.command == "batch":
            if args.langfuse and not args.ollama:
                parser.error("batch --langfuse requires --ollama")
            with local_tracing(args.langfuse) as client:
                return run_batch(
                    Path("examples/candidates_200.json"),
                    Settings(),
                    live=args.ollama,
                    case_ids=args.case,
                    langfuse=client,
                )
        elif args.command == "benchmark":
            return benchmark(Path("examples") / f"{args.suite}.json", OllamaProvider(Settings()))
        elif args.command == "sanitize-samples":
            sanitize_samples(Path("examples"), OllamaProvider(Settings()))
            return 0
        elif args.command in ("evaluate-samples", "revise-samples"):
            evaluate_samples(
                Path("examples"),
                OllamaProvider(Settings()),
                revise=args.command == "revise-samples",
            )
            return 0
        elif args.command == "review-emails":
            provider = OllamaProvider(Settings(ollama_model=args.model))
            return review_emails(Path("examples/full_review.json"), provider)
        elif args.command == "preview-emails":
            provider = OllamaProvider(Settings(ollama_model=args.model))
            samples = Path("examples/full_emails.json")
            for case in json.loads(samples.read_text(encoding="utf-8")):
                draft = provider.generate_email(**case)
                print(f"Subject: {draft.email_subject}\n\n{draft.email_body}\n", flush=True)
            return 0
        elif args.command == "compose-samples":
            settings = Settings()
            preview_demo(
                Path("examples"),
                settings.runtime_dir / ("reframed-drafts" if args.reframe else "ollama-drafts"),
                ollama=OllamaProvider(settings),
                reframe=args.reframe,
            )
            return 0
        elif args.command == "demo":
            settings = Settings()
            with local_tracing(args.langfuse) as client:
                preview_demo(
                    Path("examples"),
                    settings.runtime_dir / ("graph-drafts" if args.ollama else "drafts"),
                    ollama=OllamaProvider(settings) if args.ollama else None,
                    diagram=args.diagram,
                    langfuse=client,
                    trace_content=args.trace_content,
                )
            return 0
        else:
            event = DecisionChange.model_validate_json(args.event.read_bytes())
            result = FeedbackGraph().run(event.model_dump(), thread_id="offline-preview")
            print(f"{result['outcome'].upper()}  {result['reason']}")
    except ValidationError:
        print("Check failed. Invalid input data.", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Check failed. {exc}", file=sys.stderr)
        return 1
    print("Offline only. No draft created or message sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
