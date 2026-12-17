from uuid import UUID

import httpx

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.entities import OutboxMessage


class HttpEventSender:
    def __init__(
        self,
        client: httpx.AsyncClient,
        checks_url: str,
        similarity_url: str,
        timeout_seconds: float = 5,
    ):
        self.client = client
        self.routes = {
            "CodeCheckRequested": checks_url.rstrip("/") + "/checks",
            "SimilarityCheckRequested": similarity_url.rstrip("/") + "/similarity-runs",
        }
        self.timeout_seconds = timeout_seconds

    async def send(self, message: OutboxMessage) -> None:
        url = self.routes.get(message.event_type)
        if url is None:
            raise DeliveryError(DeliveryFailure.UNSUPPORTED_EVENT)
        headers = {"Idempotency-Key": str(message.id)}
        identifier = message.payload.get("request_id")
        if identifier is not None:
            headers["X-Request-ID"] = str(UUID(str(identifier)))
        try:
            response = await self.client.post(
                url,
                json=message.payload,
                headers=headers,
                timeout=self.timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
        except httpx.RequestError as exc:
            raise DeliveryError(DeliveryFailure.NETWORK_ERROR) from exc
        if not response.is_success:
            raise DeliveryError(DeliveryFailure.HTTP_ERROR,
                                response.status_code)
