"""Set up the feedback agent, start Google automation or run fictional examples."""

import argparse
import asyncio
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.experiments.batch import run_batch
from candidate_feedback.experiments.benchmark import benchmark, review_emails
from candidate_feedback.experiments.demo import (
    evaluate_samples,
    preview_demo,
    preview_emails,
    sanitize_samples,
)
from candidate_feedback.observability.tracing import local_tracing
from candidate_feedback.providers.llm import ModelProvider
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


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("start", help="Run the Google Sheets webhook and Cloudflare tunnel")
    commands.add_parser("setup", help="Set up models, Google Sheets and Gmail from scratch")
    commands.add_parser("google-tools", help="List Gmail and Sheets MCP tools without calling them")
    live = commands.add_parser("google-run", help="Prepare one unsent Gmail draft from Sheets")
    live.add_argument("spreadsheet_id")
    live.add_argument("application_id")
    google = commands.add_parser("google-auth", help="Check local Google OAuth configuration")
    google.add_argument("--login", action="store_true", help="Sign in and store a refresh token")
    google.add_argument("--pair", action="store_true", help="Pair a private template copy")
    google.add_argument(
        "--tracker", help="Verify Gmail tools and check tracker headers and pairing status"
    )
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
    commands.add_parser(
        "sanitize-samples", help="Test the selected sanitizer on fictional interview notes"
    )
    review = commands.add_parser(
        "benchmark", help="Score the selected evaluator on fictional feedback"
    )
    review.add_argument("--suite", choices=["benchmark", "replay", "holdout"], default="benchmark")
    batch = commands.add_parser("batch", help="Check 200 fictional decision changes")
    for command in (demo, batch):
        inference = command.add_mutually_exclusive_group()
        inference.add_argument("--ollama", action="store_true", help="Force local Ollama only")
        inference.add_argument("--models", action="store_true", help="Use providers from .env")
    batch.add_argument("--case", action="append", help="Run one fictional ID, repeat for more")
    batch.add_argument("--langfuse", action="store_true", help="Trace live workflow metrics")
    commands.add_parser("evaluate-samples", help="Review fixed fictional drafts")
    commands.add_parser("revise-samples", help="Revise rejected examples once and review again")
    for name, help_text in (
        ("preview-emails", "Print four full emails without evaluation or delivery"),
        ("review-emails", "Review and repair fictional emails without delivery"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--model", default="qwen3:8b", help="Model for Qwen steps only")
    compose = commands.add_parser("compose-samples", help="Write local sample drafts")
    compose.add_argument(
        "--reframe", action="store_true", help="Try personal comments and blunt task feedback"
    )
    preview = commands.add_parser("preview", help="Check one synthetic decision change")
    preview.add_argument("event", type=Path, help="Path to a JSON event in examples/")
    args = parser.parse_args()
    if args.command == "google-auth" and args.pair and not args.tracker:
        parser.error("--pair requires --tracker")
    if args.command == "batch" and args.langfuse and not (args.ollama or args.models):
        parser.error("batch --langfuse requires --ollama or --models")
    if args.command == "demo" and args.trace_content and not args.langfuse:
        parser.error("--trace-content requires --langfuse")
    return args


def _google(args: argparse.Namespace) -> int:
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
    from candidate_feedback.google_workspace.auth import configure_google, interactive_login

    if args.login and sys.stdin.isatty():
        if not interactive_login():
            return 130
    elif args.login or not args.tracker:
        configure_google(login=args.login)
    if args.tracker:
        from candidate_feedback.google_workspace.mcp import verify_workspace

        asyncio.run(verify_workspace(args.tracker, pair=args.pair))
    return 0


def _examples(args: argparse.Namespace, settings: Settings) -> int:
    examples = Path("examples")
    if args.command in {"demo", "batch"}:
        if args.ollama:
            settings = settings.local_only()
        live = args.ollama or args.models
        with local_tracing(args.langfuse) as client:
            if args.command == "batch":
                return run_batch(
                    examples / "candidates_200.json",
                    settings,
                    live=live,
                    case_ids=args.case,
                    langfuse=client,
                )
            preview_demo(
                examples,
                settings.runtime_dir / ("graph-drafts" if live else "drafts"),
                models=ModelProvider(settings) if live else None,
                diagram=args.diagram,
                langfuse=client,
                trace_content=args.trace_content,
            )
        return 0

    provider = ModelProvider(settings)
    if args.command == "benchmark":
        return benchmark(examples / "benchmarks" / f"{args.suite}.json", provider)
    if args.command == "review-emails":
        return review_emails(examples / "emails/full_review.json", provider)
    if args.command == "preview-emails":
        preview_emails(examples, provider)
    elif args.command == "sanitize-samples":
        sanitize_samples(examples, provider)
    elif args.command in {"evaluate-samples", "revise-samples"}:
        evaluate_samples(examples, provider, revise=args.command == "revise-samples")
    elif args.command == "compose-samples":
        preview_demo(
            examples,
            settings.runtime_dir / ("reframed-drafts" if args.reframe else "ollama-drafts"),
            models=provider,
            reframe=args.reframe,
        )
    return 0


def main() -> int:
    args = _parse_args()
    try:
        if args.command == "start":
            from candidate_feedback.start import start

            return start()
        if args.command == "setup":
            from candidate_feedback.setup import setup

            return setup()
        if args.command.startswith("google-"):
            return _google(args)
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
                provider = ModelProvider(settings.local_only())
                print(
                    f"Checking {provider.model} locally. The first load may take a few minutes.",
                    flush=True,
                )
                provider.check_connection()
                print(f"OK  Ollama {provider.model} returned a validated JSON response")
        elif args.command == "preview":
            event = DecisionChange.model_validate_json(args.event.read_bytes())
            result = FeedbackGraph().run(event.model_dump(), thread_id="offline-preview")
            print(f"{result['outcome'].upper()}  {result['reason']}")
        else:
            settings = Settings(ollama_model=args.model) if hasattr(args, "model") else Settings()
            return _examples(args, settings)
    except ValidationError:
        print("Check failed. Invalid input data.", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Check failed. {exc}", file=sys.stderr)
        return 1
    print("No draft created or message sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
