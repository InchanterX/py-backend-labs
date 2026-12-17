"""Authenticate raw webhook bodies before deserializing their contents."""

import hashlib
import hmac
import json
import time

from fastapi import Request
from pydantic import ValidationError

from src.core.errors import DomainError
from src.core.schemas.events import CheckEvent, SimilarityEvent
from src.core.services.inbox import InboxService


def verify_signature(secret, timestamp, signature, body, now, tolerance):
    if (
        not timestamp
        or not timestamp.isascii()
        or not timestamp.isdigit()
        or len(timestamp) > 12
        or abs(now - int(timestamp)) > tolerance
    ):
        raise DomainError(401, "WEBHOOK_UNAUTHORIZED")
    expected = (
        "sha256="
        + hmac.new(
            secret.encode(), timestamp.encode("ascii") + b"." + body, hashlib.sha256
        ).hexdigest()
    )
    if not signature or not signature.isascii() or not hmac.compare_digest(expected, signature):
        raise DomainError(401, "WEBHOOK_UNAUTHORIZED")


async def receive_event(request: Request, kind: str):
    settings = request.app.state.settings
    secret = getattr(settings, f"webhook_{kind}_secret")
    if secret is None:
        raise DomainError(503, "WEBHOOK_NOT_CONFIGURED")
    chunks = []
    length = 0
    async for chunk in request.stream():
        length += len(chunk)
        if length > settings.webhook_max_body_bytes:
            raise DomainError(413, "PAYLOAD_TOO_LARGE")
        chunks.append(chunk)
    body = b"".join(chunks)
    verify_signature(
        secret.get_secret_value(),
        request.headers.get("X-Webhook-Timestamp"),
        request.headers.get("X-Webhook-Signature"),
        body,
        time.time(),
        settings.webhook_tolerance_seconds,
    )
    model = CheckEvent if kind == "check" else SimilarityEvent
    try:
        event = model.model_validate_json(body)
        canonical = json.dumps(
            event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (ValidationError, ValueError) as exc:
        raise DomainError(422, "VALIDATION_ERROR",
                          "Invalid event payload") from exc
    digest = hashlib.sha256((kind + "\0" + canonical).encode()).hexdigest()
    data = event.model_dump(exclude={"event_id", "run_id", "occurred_at"})
    if data.get("artifacts_url") is not None:
        data["artifacts_url"] = str(data["artifacts_url"])
    if data.get("snapshot") is not None:
        data["snapshot"]["storage_url"] = str(data["snapshot"]["storage_url"])
    await InboxService(request.app.state.uow_factory, settings.transaction_timeout_seconds).handle(
        kind, event.event_id, event.run_id, data, digest
    )
    return {"accepted": True}
