"""Read external check results; durable command delivery belongs to Outbox."""

import asyncio
from uuid import UUID

import httpx
from pydantic import ValidationError

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.errors import DomainError
from src.core.schemas.checks import CheckResult
from src.infrastructure.http_policy import TRANSIENT_STATUSES, HttpPolicy


class HttpCheckResultClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str | None,
        timeout: float = 5,
        concurrency: int = 10,
        *,
        failure_threshold: int = 5,
        recovery_seconds: float = 30,
        connect_timeout: float = 2,
        pool_timeout: float = 1,
    ):
        self.client = client
        self.base_url = base_url
        self.timeout = timeout
        self.policy = HttpPolicy(
            concurrency, failure_threshold, recovery_seconds)
        self.semaphore = self.policy.semaphore
        self.connect_timeout = connect_timeout
        self.pool_timeout = pool_timeout

    async def fetch_result(self, run_id: UUID) -> dict:
        if self.base_url is None:
            raise DomainError(503, "UPSTREAM_UNAVAILABLE",
                              "Check service URL is not configured")

        base_url = self.base_url

        async def fetch():
            try:
                response = await self.client.get(
                    f"{base_url.rstrip('/')}/checks/{run_id}",
                    timeout=httpx.Timeout(
                        self.timeout, connect=self.connect_timeout, pool=self.pool_timeout
                    ),
                )
                if not response.is_success:
                    raise DeliveryError(
                        DeliveryFailure.HTTP_ERROR,
                        response.status_code,
                        retryable=response.status_code in TRANSIENT_STATUSES,
                    )
                data = CheckResult.model_validate(response.json()).model_dump()
                if data["artifacts_url"] is not None:
                    data["artifacts_url"] = str(data["artifacts_url"])
                if data["snapshot"] is not None:
                    data["snapshot"]["storage_url"] = str(
                        data["snapshot"]["storage_url"])
                return data
            except httpx.TimeoutException as exc:
                raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
            except httpx.RequestError as exc:
                raise DeliveryError(DeliveryFailure.SEND_FAILED) from exc
            except (ValidationError, ValueError) as exc:
                raise DeliveryError(
                    DeliveryFailure.INVALID_RESPONSE, retryable=False) from exc

        try:
            async with asyncio.timeout(self.timeout):
                return await self.policy.execute(fetch)
        except TimeoutError as exc:
            raise DomainError(504, "UPSTREAM_TIMEOUT") from exc
        except DeliveryError as exc:
            if exc.failure == DeliveryFailure.TIMEOUT:
                raise DomainError(504, "UPSTREAM_TIMEOUT") from exc
            status = 503 if exc.retryable else 502
            raise DomainError(
                status, "UPSTREAM_UNAVAILABLE" if status == 503 else "UPSTREAM_INVALID_RESPONSE"
            ) from exc
