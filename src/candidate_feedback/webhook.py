"""Local receiver for single Google Sheets rejection edits."""

import asyncio
import logging
import os
import re
import secrets
import time
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from candidate_feedback.google_workspace.auth import credential_store
from candidate_feedback.google_workspace.pairing import saved_key, sign
from candidate_feedback.google_workspace.workflow import run_live
from candidate_feedback.schemas import ApplicationId, Decision
from candidate_feedback.settings import Settings

logger = logging.getLogger("uvicorn.error")
MAX_EVENT_BYTES = 4096
MAX_SKEW = 300


class RejectionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    application_id: ApplicationId
    previous_decision: Decision | None
    decision: Literal["Rejected"]

    @model_validator(mode="after")
    def new_rejection(self):
        if self.previous_decision == self.decision:
            raise ValueError("Expected a new rejection")
        return self


async def _signed_event(request: Request, secret: str) -> tuple[RejectionEvent, str, int]:
    """Verify the exact bytes signed by Code.gs before parsing any fields."""
    headers = request.headers.getlist("authorization")
    match = re.fullmatch(
        r"Feedback ([0-9]{10})\.([A-Za-z0-9+/]{43}=)", headers[0] if len(headers) == 1 else ""
    )
    if not match:
        raise HTTPException(401, "Unauthorized")
    stamp, signature = match.groups()
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_EVENT_BYTES:
            raise HTTPException(413, "Event too large")
        body.extend(chunk)

    expected = sign(secret, f"event:{stamp}:".encode() + body)
    if abs(time.time() - int(stamp)) > MAX_SKEW or not secrets.compare_digest(signature, expected):
        raise HTTPException(401, "Unauthorized")
    try:
        event = RejectionEvent.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Invalid rejection event") from None
    return event, signature, int(stamp) + MAX_SKEW


def create_app(*, spreadsheet_id: str | None = None, handler=None) -> FastAPI:
    if spreadsheet_id is None:
        spreadsheet_id = Settings().spreadsheet_id
    if handler is None:
        handler = run_live
    if not spreadsheet_id:
        raise RuntimeError("Set FEEDBACK_SPREADSHEET_ID before starting the webhook.")
    secret = saved_key(credential_store(), spreadsheet_id)
    if not secret or len(secret) < 32:
        raise RuntimeError("Configure a webhook secret before starting the server.")
    app = FastAPI(openapi_url=None, redirect_slashes=False)
    app.state.instance = secrets.token_hex(16)

    @app.get("/health")
    async def health():
        return JSONResponse({"instance": app.state.instance}, headers={"Cache-Control": "no-store"})

    # One local worker. Reserve IDs before acknowledging overlapping edits.
    worker = asyncio.Lock()
    pending: set[str] = set()
    # Keep only valid signatures during their acceptance window, never request bodies.
    seen: dict[str, int] = {}
    # Preserve unresolved writes across a planned restart.
    review = set(os.environ.get("FEEDBACK_REVIEW_IDS", "").split())

    async def process(event: RejectionEvent):
        key = event.application_id
        try:
            async with worker:
                result = await handler(
                    spreadsheet_id, key, previous_decision=event.previous_decision
                )
            if result["outcome"] not in {"completed", "skip"}:
                review.add(key)
                logger.warning("Check Gmail and Sheets for %r", key)
            else:
                logger.info("Feedback workflow: %s", result["outcome"])
        except Exception as exc:
            # The draft may already exist if the tracker write failed.
            review.add(key)
            logger.error("Check Gmail and Sheets for %r (%s)", key, type(exc).__name__)
        finally:
            pending.discard(key)

    @app.post("/webhooks/rejection", status_code=202)
    async def rejection(request: Request, tasks: BackgroundTasks):
        event, signature, expires = await _signed_event(request, secret)
        if event.application_id in review:
            return JSONResponse({"status": "needs_review"}, 409)
        if event.application_id in pending:
            return {"status": "pending"}
        now = time.time()
        for key, expiry in list(seen.items()):
            if expiry < now:
                del seen[key]
        if signature in seen:
            return {"status": "duplicate"}
        seen[signature] = expires
        pending.add(event.application_id)
        tasks.add_task(process, event)
        return {"status": "accepted"}

    return app
