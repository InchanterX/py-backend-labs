"""Read external check results; durable command delivery belongs to Outbox."""

import asyncio
from uuid import UUID

import httpx
from pydantic import ValidationError

from src.core.errors import DomainError
from src.core.schemas.checks import CheckResult


class HttpCheckResultClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str | None,
        timeout: float = 5,
        concurrency: int = 10,
    ):
        self.client = client
        self.base_url = base_url
        self.timeout = timeout
        self.semaphore = asyncio.Semaphore(concurrency)

    async def fetch_result(self, run_id: UUID) -> dict:
        if self.base_url is None:
            raise DomainError(503, "UPSTREAM_UNAVAILABLE",
                              "Check service URL is not configured")
        try:
            async with asyncio.timeout(self.timeout), self.semaphore:
                response = await self.client.get(
                    f"{self.base_url.rstrip('/')}/checks/{run_id}", timeout=self.timeout
                )
                response.raise_for_status()
                data = CheckResult.model_validate(response.json()).model_dump()
                if data["artifacts_url"] is not None:
                    data["artifacts_url"] = str(data["artifacts_url"])
                if data["snapshot"] is not None:
                    data["snapshot"]["storage_url"] = str(
                        data["snapshot"]["storage_url"])
                return data
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise DomainError(504, "UPSTREAM_TIMEOUT") from exc
        except httpx.HTTPStatusError as exc:
            status = 503 if exc.response.status_code in {
                429, 502, 503, 504} else 502
            raise DomainError(
                status, "UPSTREAM_UNAVAILABLE" if status == 503 else "UPSTREAM_INVALID_RESPONSE"
            ) from exc
        except httpx.RequestError as exc:
            raise DomainError(503, "UPSTREAM_UNAVAILABLE") from exc
        except (ValidationError, ValueError) as exc:
            raise DomainError(502, "UPSTREAM_INVALID_RESPONSE") from exc
