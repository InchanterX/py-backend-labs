"""Per-receiver bulkhead and circuit breaker; durable retries belong to Outbox."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from src.core.delivery import DeliveryError, DeliveryFailure

TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}


def retry_after_seconds(value: str | None, maximum=3600, now=None) -> float | None:
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit() and len(value) <= 12:
            seconds = float(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            seconds = (date - (now or datetime.now(UTC))).total_seconds()
        return max(0, min(seconds, maximum))
    except (ValueError, TypeError, OverflowError):
        return None


class HttpPolicy:
    def __init__(
        self,
        concurrency=10,
        failure_threshold=5,
        recovery_seconds=30,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.semaphore = asyncio.Semaphore(concurrency)
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self.clock = clock
        self.failures = 0
        self.open_until = 0.0
        self.probing = False
        self.generation = 0
        self.lock = asyncio.Lock()

    async def execute[T](
        self, operation: Callable[[], Awaitable[T]], timeout: float | None = None
    ) -> T:
        deadline = asyncio.get_running_loop().time() + timeout if timeout is not None else None
        # Waiting for capacity is bounded but is not a failure of the receiver.
        async with asyncio.timeout_at(deadline):
            await self.semaphore.acquire()
        try:
            return await self._execute(operation, deadline)
        finally:
            self.semaphore.release()

    async def _execute[T](self, operation: Callable[[], Awaitable[T]], deadline: float | None) -> T:

        async with self.lock:
            now = self.clock()
            if now < self.open_until or self.probing:
                raise DeliveryError(
                    DeliveryFailure.CIRCUIT_OPEN, retry_after=max(0.1, self.open_until - now)
                )
            probe = self.open_until > 0
            self.probing = probe
            generation = self.generation
        try:
            async with asyncio.timeout_at(deadline):
                result = await operation()
        except TimeoutError as exc:
            await self.finish(generation, probe, True)
            raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
        except DeliveryError as exc:
            await self.finish(generation, probe, exc.retryable)
            raise
        except BaseException:
            async with self.lock:
                if generation == self.generation and probe:
                    self.probing = False
            raise
        await self.finish(generation, probe, False)
        return result

    async def finish(self, generation, probe, failed):
        async with self.lock:
            if generation != self.generation:
                return
            if failed:
                self.failures += 1
                if probe or self.failures >= self.failure_threshold:
                    self.open_until = self.clock() + self.recovery_seconds
                    self.generation += 1
                    self.probing = False
            else:
                self.failures = 0
                self.open_until = 0
                self.probing = False
