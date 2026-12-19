import asyncio
import logging
from contextlib import suppress

import httpx

from src.core.config import Settings
from src.core.ports import UnitOfWorkFactory
from src.core.services.outbox import OutboxProcessor
from src.infrastructure.outbox import HttpEventSender

logger = logging.getLogger(__name__)


def build_outbox_processor(
    config: Settings, factory: UnitOfWorkFactory, client: httpx.AsyncClient
) -> OutboxProcessor:
    sender = HttpEventSender(
        client,
        str(config.checks_base_url),
        str(config.similarity_base_url),
        config.outbox_send_timeout_seconds,
        checks_concurrency=config.checks_concurrency,
        similarity_concurrency=config.similarity_concurrency,
        failure_threshold=config.http_failure_threshold,
        recovery_seconds=config.http_recovery_seconds,
        connect_timeout=config.http_connect_timeout_seconds,
        pool_timeout=config.http_pool_timeout_seconds,
        retry_after_max_seconds=config.http_retry_after_max_seconds,
    )
    return OutboxProcessor(
        factory,
        sender,
        lease_seconds=config.outbox_lease_seconds,
        send_timeout_seconds=config.outbox_send_timeout_seconds,
        retry_base_seconds=config.outbox_retry_base_seconds,
        retry_max_seconds=config.outbox_retry_max_seconds,
        max_attempts=config.outbox_max_attempts,
        transaction_timeout_seconds=config.transaction_timeout_seconds,
    )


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
            except Exception as exc:  # pylint: disable=broad-exception-caught
                # Leave failed claim/ack transactions recoverable through the lease.
                logger.error("Outbox iteration failed type=%s",
                             type(exc).__name__)
                processed = False
            if not processed and not self.stopping.is_set():
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.stopping.wait(), self.poll_interval_seconds)
