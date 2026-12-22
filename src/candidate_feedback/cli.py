"""Offline commands for verifying the local environment and event contract."""

import argparse
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import ValidationError

from candidate_feedback.demo import preview_demo
from candidate_feedback.graph import FeedbackGraph
from candidate_feedback.schemas import DecisionChange
from candidate_feedback.settings import Settings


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
    commands.add_parser("check", help="Run an offline graph and verify SQLite recovery")
    commands.add_parser("demo", help="Replay fictional applications from the examples directory")
    preview = commands.add_parser("preview", help="Check one synthetic decision change")
    preview.add_argument("event", type=Path, help="Path to a JSON event in examples/")
    args = parser.parse_args()

    try:
        if args.command == "check":
            check_environment(Settings())
            print(f"OK  LangGraph {version('langgraph')} and Pydantic {version('pydantic')}")
            print("OK  SQLite checkpoint restored after reopening the database")
        elif args.command == "demo":
            preview_demo(Path("examples"))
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
