import asyncio
import logging
import random
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.entities import OutboxMessage, utcnow
from src.core.ports import BoundedEventSender, EventSender, UnitOfWorkFactory
from src.core.transactions import transaction

logger = logging.getLogger(__name__)


class OutboxProcessor:
    def __init__(
        self,
        factory: UnitOfWorkFactory,
        sender: EventSender,
        *,
        lease_seconds: float = 30,
        send_timeout_seconds: float = 5,
        retry_base_seconds: float = 2,
        retry_max_seconds: float = 60,
        max_attempts: int = 5,
        transaction_timeout_seconds: float = 5,
        clock: Callable[[], datetime] = utcnow,
        jitter: Callable[[float, float], float] = random.uniform,
    ):
        self.factory = factory
        self.sender = sender
        self.lease_seconds = lease_seconds
        self.send_timeout_seconds = send_timeout_seconds
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.max_attempts = max_attempts
        self.transaction_timeout_seconds = transaction_timeout_seconds
        self.clock = clock
        self.jitter = jitter

    def retry_delay(self, attempts: int) -> float:
        # Saturate the exponent even after indefinitely many failures.
        ceiling = self.retry_base_seconds
        for _ in range(max(0, attempts - 1)):
            ceiling = min(self.retry_max_seconds, ceiling * 2)
            if ceiling >= self.retry_max_seconds:
                break
        ceiling = min(ceiling, self.retry_max_seconds)
        return self.jitter(ceiling * 0.8, ceiling)

    async def claim(self) -> OutboxMessage | None:
        async with transaction(self.factory, self.transaction_timeout_seconds) as uow:
            now = self.clock()
            return await uow.outbox.claim_next(
                now,
                now + timedelta(seconds=self.lease_seconds),
                uuid4(),
                max_attempts=self.max_attempts,
            )

    async def settle(
        self,
        message_id: UUID,
        token: UUID,
        error: str | None,
        *,
        retryable: bool = True,
        retry_after: float | None = None,
    ) -> bool:
        async with transaction(self.factory, self.transaction_timeout_seconds) as uow:
            row = await uow.outbox.get(message_id)
            now = self.clock()
            if (
                row is None
                or row.published_at is not None
                or row.stopped_at is not None
                or row.lease_token != token
                or row.lease_until is None
                or row.lease_until <= now
            ):
                return False
            if error is None:
                row.published_at = now
                row.last_error = None
            else:
                row.last_error = error
                if not retryable or row.attempts >= self.max_attempts:
                    row.stopped_at = now
                else:
                    row.next_attempt_at = now + timedelta(
                        seconds=max(self.retry_delay(row.attempts), retry_after or 0)
                    )
            row.lease_until = None
            row.lease_token = None
            row.updated_at = now
            await uow.outbox.save(row)
            return True

    async def run_once(self) -> bool:
        """Return False if no event was due; storage failures propagate to the runner."""
        message = await self.claim()
        if message is None:
            return False
        if message.stopped_at is not None:
            logger.warning("Outbox attempts exhausted event_id=%s", message.id)
            return True
        error = None
        retryable = True
        retry_after = None
        try:
            # No transaction remains open during network I/O.
            # A bounded adapter must observe its own timeout to update its breaker.
            # Keep the outer guard for senders without an equally strict deadline.
            timeout: float | None = self.send_timeout_seconds
            if (
                isinstance(self.sender, BoundedEventSender)
                and self.sender.timeout_seconds <= self.send_timeout_seconds
            ):
                timeout = None
            async with asyncio.timeout(timeout):
                await self.sender.send(message)
        except TimeoutError:
            error = DeliveryFailure.TIMEOUT.value
        except DeliveryError as exc:
            error = exc.code
            retryable = exc.retryable
            retry_after = exc.retry_after
        except Exception:  # pylint: disable=broad-exception-caught
            # Never persist raw exceptions: they may contain URLs, tokens or bodies.
            error = DeliveryFailure.SEND_FAILED.value
        if error is not None:
            logger.warning(
                "Outbox send failed event_id=%s request_id=%s code=%s",
                message.id,
                message.payload.get("request_id"),
                error,
            )
        assert message.lease_token is not None
        accepted = await self.settle(
            message.id, message.lease_token, error, retryable=retryable, retry_after=retry_after
        )
        if not accepted:
            logger.info("Outbox lease lost event_id=%s", message.id)
        return True
