import logging
from uuid import UUID, uuid4

from fastapi import Request
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from src.core.context import request_id
from src.core.errors import DomainError

logger = logging.getLogger(__name__)


def response(request, status, code, message, headers=None):
    return JSONResponse(
        status_code=status,
        headers=headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "status": status,
                "path": request.url.path,
                "request_id": str(request.state.request_id),
            }
        },
    )


async def domain_error(request: Request, exc: Exception):
    assert isinstance(exc, DomainError)
    return response(request, exc.status, exc.code, exc.message)


async def http_error(request: Request, exc: Exception):
    assert isinstance(exc, HTTPException)
    codes = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
    code = (
        exc.detail
        if isinstance(exc.detail, str) and exc.detail.isupper()
        else codes.get(exc.status_code, "HTTP_ERROR")
    )
    return response(request, exc.status_code, code, str(exc.detail), exc.headers)


async def validation_error(request: Request, exc: Exception):
    return response(request, 422, "VALIDATION_ERROR", "Request validation failed")


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = dict(scope["headers"]).get(b"x-request-id", b"")
        try:
            identifier = UUID(raw.decode("ascii"))
        except (ValueError, UnicodeError):
            identifier = uuid4()
        scope.setdefault("state", {})["request_id"] = identifier
        token = request_id.set(identifier)
        logger.debug("request_id=%s method=%s path=%s",
                     identifier, scope["method"], scope["path"])
        started = False

        async def send_with_id(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message["headers"] = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"
                ]
                message["headers"].append(
                    (b"x-request-id", str(identifier).encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            logger.exception(
                "Unhandled request failure request_id=%s", identifier)
            if started:
                raise
            error = response(Request(scope), 500,
                             "INTERNAL_ERROR", "Internal server error")
            await error(scope, receive, send_with_id)
        finally:
            request_id.reset(token)


async def storage_error(request: Request, exc: Exception):
    return response(request, 409, "CONFLICT", "Database constraint conflict")
