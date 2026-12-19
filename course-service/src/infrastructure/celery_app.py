import asyncio
from contextlib import AsyncExitStack
from math import ceil

import httpx
from celery import Celery, Task
from celery.signals import worker_process_shutdown, worker_shutdown

from src.core.config import Settings
from src.core.errors import DomainError
from src.core.services.outbox import OutboxProcessor
from src.infrastructure.outbox_worker import build_outbox_processor
from src.infrastructure.postgres.database import Database

TASK_NAME = "course_service.process_outbox"
RETRYABLE_DATABASE_ERRORS = {
    "CONCURRENT_MODIFICATION",
    "DATABASE_UNAVAILABLE",
    "IDEMPOTENCY_IN_PROGRESS",
}


class WorkerResources:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.runner = asyncio.Runner()
        self.resources = AsyncExitStack()
        self.processor: OutboxProcessor | None = None

    async def process_once(self) -> None:
        settings = self.settings
        if self.processor is None:
            database = Database(
                settings.database_url.get_secret_value(),
                schema=settings.database_schema,
                pool_size=1,
                max_overflow=0,
                lock_timeout_seconds=settings.transaction_timeout_seconds,
            )
            self.resources.push_async_callback(database.close)
            client = await self.resources.enter_async_context(
                httpx.AsyncClient(follow_redirects=False)
            )
            self.processor = build_outbox_processor(settings, database, client)
        async with asyncio.timeout(settings.outbox_lease_seconds):
            await self.processor.run_once()

    def close(self) -> None:
        try:
            self.runner.run(self.resources.aclose())
        finally:
            self.runner.close()


def create_celery_app(settings: Settings) -> Celery:
    if not (settings.outbox_enabled and settings.outbox_mode == "celery"):
        raise ValueError(
            "Celery requires OUTBOX_ENABLED=true and OUTBOX_MODE=celery")
    assert settings.celery_broker_url is not None
    app = Celery("course_service",
                 broker=settings.celery_broker_url.get_secret_value())
    interval = settings.outbox_poll_interval_seconds
    app.conf.update(
        task_default_queue="course.outbox",
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
        worker_concurrency=settings.celery_worker_concurrency,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            "global_keyprefix": f"{settings.redis_key_prefix}:celery:"},
        beat_schedule={
            "process-outbox": {
                "task": TASK_NAME,
                "schedule": interval,
                "options": {"expires": max(30, ceil(3 * interval))},
            }
        },
    )
    resources = None

    @app.task(bind=True, name=TASK_NAME, max_retries=3)
    def process_outbox(task: Task) -> None:
        nonlocal resources
        if resources is None:
            resources = WorkerResources(settings)
        try:
            resources.runner.run(resources.process_once())
        except DomainError as exc:
            if exc.code not in RETRYABLE_DATABASE_ERRORS:
                raise
            raise task.retry(exc=exc, countdown=2 **
                             task.request.retries) from exc
        except TimeoutError as exc:
            raise task.retry(exc=exc, countdown=2 **
                             task.request.retries) from exc

    def close_worker(**_signal) -> None:
        nonlocal resources
        if resources is not None:
            resources.close()
            resources = None

    worker_process_shutdown.connect(close_worker, weak=False)
    worker_shutdown.connect(close_worker, weak=False)
    return app
