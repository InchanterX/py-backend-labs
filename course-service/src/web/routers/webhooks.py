import json
from typing import Any

from fastapi import APIRouter, Request

from src.core.schemas.common import Error
from src.core.schemas.events import CheckEvent, SimilarityEvent
from src.web.webhooks import receive_event

webhooks_router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])
responses: dict[int | str, dict[str, Any]] = {
    status: {"model": Error} for status in (401, 404, 409, 413, 422, 500, 503)
}


def contract(model):
    # Keep raw-body authentication while documenting the validated JSON payload.
    schema = model.model_json_schema()

    path = "check-events" if model is CheckEvent else "similarity-events"
    prefix = (
        f"#/paths/~1api~1v1~1webhooks~1{path}/post/requestBody/"
        "content/application~1json/schema/$defs/"
    )
    schema = json.loads(json.dumps(schema).replace("#/$defs/", prefix))
    return {
        "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}},
        "parameters": [
            {
                "name": name,
                "in": "header",
                "required": True,
                "schema": {"type": "string"},
                "description": description,
            }
            for name, description in [
                ("X-Webhook-Timestamp", "Unix seconds, included in the HMAC"),
                ("X-Webhook-Signature",
                 "sha256=<hex>; HMAC-SHA256(timestamp + '.' + raw body)"),
            ]
        ],
    }


@webhooks_router.post("/check-events", responses=responses, openapi_extra=contract(CheckEvent))
async def check_event(request: Request) -> dict[str, bool]:
    return await receive_event(request, "check")


@webhooks_router.post(
    "/similarity-events", responses=responses, openapi_extra=contract(SimilarityEvent)
)
async def similarity_event(request: Request) -> dict[str, bool]:
    return await receive_event(request, "similarity")
