import asyncio
from uuid import UUID

import httpx

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.entities import OutboxMessage
from src.infrastructure.http_policy import TRANSIENT_STATUSES, HttpPolicy, retry_after_seconds


class HttpEventSender:
    def __init__(
        self,
        client: httpx.AsyncClient,
        checks_url: str,
        similarity_url: str,
        timeout_seconds: float = 5,
        *,
        checks_concurrency=10,
        similarity_concurrency=10,
        failure_threshold=5,
        recovery_seconds=30,
        connect_timeout=2,
        pool_timeout=1,
        retry_after_max_seconds=3600,
    ):
        self.client = client
        self.routes = {
            "CodeCheckRequested": checks_url.rstrip("/") + "/checks",
            "SimilarityCheckRequested": similarity_url.rstrip("/") + "/similarity-runs",
        }
        self.timeout_seconds = timeout_seconds
        self.timeout = httpx.Timeout(
            timeout_seconds, connect=connect_timeout, pool=pool_timeout)
        self.retry_after_max_seconds = retry_after_max_seconds
        self.policies = {
            name: HttpPolicy(limit, failure_threshold, recovery_seconds)
            for name, limit in [
                ("CodeCheckRequested", checks_concurrency),
                ("SimilarityCheckRequested", similarity_concurrency),
            ]
        }

    async def send(self, message: OutboxMessage) -> None:
        url = self.routes.get(message.event_type)
        if url is None:
            raise DeliveryError(
                DeliveryFailure.UNSUPPORTED_EVENT, retryable=False)
        headers = {"Idempotency-Key": str(message.id)}
        identifier = message.payload.get("request_id")
        if identifier is not None:
            headers["X-Request-ID"] = str(UUID(str(identifier)))

        async def post():
            try:
                response = await self.client.post(
                    url,
                    json=message.payload,
                    headers=headers,
                    timeout=self.timeout,
                    follow_redirects=False,
                )
            except httpx.TimeoutException as exc:
                raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
            except httpx.RequestError as exc:
                raise DeliveryError(DeliveryFailure.NETWORK_ERROR) from exc
            if not response.is_success:
                transient = response.status_code in TRANSIENT_STATUSES
                delay = (
                    retry_after_seconds(
                        response.headers.get(
                            "Retry-After"), self.retry_after_max_seconds
                    )
                    if transient
                    else None
                )
                raise DeliveryError(
                    DeliveryFailure.HTTP_ERROR,
                    response.status_code,
                    retryable=transient,
                    retry_after=delay,
                )

        try:
            async with asyncio.timeout(self.timeout_seconds):
                await self.policies[message.event_type].execute(post)
        except TimeoutError as exc:
            raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
