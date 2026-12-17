import asyncio
import logging
from contextlib import suppress

from src.core.services.outbox import OutboxProcessor

logger = logging.getLogger(__name__)


class OutboxRunner:
    def __init__(
        self,
        processor: OutboxProcessor,
        poll_interval_seconds: float = 1,
        shutdown_timeout_seconds: float = 5,
    ):
        self.processor = processor
        self.poll_interval_seconds = poll_interval_seconds
        self.shutdown_timeout_seconds = shutdown_timeout_seconds
        self.stopping = asyncio.Event()
        self.task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self.task is not None and not self.task.done():
            raise RuntimeError("Outbox runner is already running")
        self.stopping.clear()
        self.task = asyncio.create_task(
            self.run(), name="course-service-outbox")

    async def stop(self) -> None:
        self.stopping.set()
        if self.task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(self.task), self.shutdown_timeout_seconds)
        except TimeoutError:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def run(self) -> None:
        while not self.stopping.is_set():
            try:
                processed = await self.processor.run_once()
            except Exception as exc:
                # Leave failed claim/ack transactions recoverable through the lease.
                logger.error("Outbox iteration failed type=%s",
                             type(exc).__name__)
                processed = False
            if not processed and not self.stopping.is_set():
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.stopping.wait(), self.poll_interval_seconds)
