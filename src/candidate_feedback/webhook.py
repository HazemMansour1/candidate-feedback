"""Local receiver for single Google Sheets rejection edits."""

import asyncio
import base64
import hmac
import logging
import os
import secrets
import time
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, model_validator

from candidate_feedback.google_workspace.auth import credential_store
from candidate_feedback.google_workspace.workflow import run_live
from candidate_feedback.schemas import ApplicationId, Decision
from candidate_feedback.settings import Settings

logger = logging.getLogger("uvicorn.error")
SERVICE = "candidate-feedback.webhook"
ACCOUNT = "shared-secret"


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


def sign(secret: str, message: bytes) -> str:
    digest = hmac.digest(secret.encode(), message, "sha256")
    return base64.b64encode(digest).decode("ascii")


async def authenticated(request: Request, secret: str) -> bool:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        return False
    header = headers[0]
    if not header.startswith("Feedback "):
        return secrets.compare_digest(header.encode(), f"Bearer {secret}".encode())
    stamp, _, signature = header[9:].partition(".")
    if not (stamp.isascii() and stamp.isdigit() and len(stamp) == 10):
        return False
    if abs(time.time() - int(stamp)) > 300 or not signature.isascii():
        return False
    body = await request.body()
    expected = sign(secret, f"event:{stamp}:".encode() + body)
    return secrets.compare_digest(signature, expected)


def create_app() -> FastAPI:
    vault = credential_store()
    secret = vault.get_password(SERVICE, ACCOUNT)
    if not secret or len(secret) < 32:
        raise RuntimeError("Configure a webhook secret before starting the server.")
    app = FastAPI(openapi_url=None)
    app.state.instance = secrets.token_hex(16)

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        if request.method == "GET" and request.url.path == "/health":
            return JSONResponse(
                {"instance": app.state.instance}, headers={"Cache-Control": "no-store"}
            )
        if not await authenticated(request, secret):
            return JSONResponse(
                {"detail": "Unauthorized"}, 401, headers={"WWW-Authenticate": "Bearer"}
            )
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_event(request: Request, exc: RequestValidationError):
        # Avoid echoing unexpected candidate information in validation errors.
        return JSONResponse({"detail": "Invalid rejection event"}, 422)

    spreadsheet_id = Settings().spreadsheet_id
    if not spreadsheet_id:
        raise RuntimeError("Set FEEDBACK_SPREADSHEET_ID before starting the webhook.")

    # One local worker. Reserve IDs before acknowledging overlapping edits.
    worker = asyncio.Lock()
    pending: set[str] = set()
    # Preserve unresolved writes across a planned restart.
    review = set(os.environ.get("FEEDBACK_REVIEW_IDS", "").split())

    async def process(event: RejectionEvent):
        key = event.application_id
        try:
            async with worker:
                result = await run_live(
                    spreadsheet_id, key, previous_decision=event.previous_decision
                )
            if result["outcome"] not in {"completed", "skip"}:
                review.add(key)
            if result["outcome"] == "completed":
                logger.info("%r: Gmail draft verified and Sheets updated", key)
            logger.info("Feedback workflow %r: %s", key, result["outcome"])
        except Exception as exc:
            # The draft may already exist if the tracker write failed.
            review.add(key)
            logger.error("Check Gmail and Sheets for %r (%s)", key, type(exc).__name__)
        finally:
            pending.discard(key)

    @app.post("/webhooks/rejection", status_code=202)
    async def rejection(event: RejectionEvent, tasks: BackgroundTasks):
        if event.application_id in review:
            return JSONResponse({"status": "needs_review"}, 409)
        if event.application_id in pending:
            return {"status": "pending"}
        logger.info("Rejection received for %r", event.application_id)
        pending.add(event.application_id)
        tasks.add_task(process, event)
        return {"status": "accepted"}

    return app


def main():
    """Provision a secret once and serve only on this computer."""
    import uvicorn

    vault = credential_store()
    if vault.get_password(SERVICE, ACCOUNT) is None:
        vault.set_password(SERVICE, ACCOUNT, secrets.token_urlsafe(32))
    uvicorn.run(create_app(), host="127.0.0.1", port=8000, access_log=False)


if __name__ == "__main__":
    main()
