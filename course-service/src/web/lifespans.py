import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from src.core.identity import CurrentUser, Role
from src.core.services.outbox import OutboxProcessor
from src.infrastructure.checks import HttpCheckResultClient
from src.infrastructure.identity import KeycloakIdentityProvider, MockIdentityProvider
from src.infrastructure.outbox import HttpEventSender
from src.infrastructure.outbox_worker import OutboxRunner
from src.infrastructure.postgres.database import Database

logger = logging.getLogger(__name__)

"""
contextmanager and asynccontextmanager transform function to a contextmanager (as with for example)
so the begining and the end will be guaranted to be executed.
Async manager used for async functions with async body.
"""


@asynccontextmanager
async def lifespan_service_router(app: FastAPI):
    logger.debug("Lifespan course service router startup")
    try:
        yield
    finally:
        logger.debug("Lifespan course service router shutdown")


@asynccontextmanager
async def lifespan_app(app: FastAPI):
    settings = app.state.settings.auth
    config = app.state.settings
    database = Database(
        config.database_url.get_secret_value(),
        schema=config.database_schema,
        pool_size=config.database_pool_size,
        max_overflow=config.database_max_overflow,
        lock_timeout_seconds=config.transaction_timeout_seconds,
    )
    app.state.uow_factory = database
    app.state.database = database
    async with httpx.AsyncClient(
        timeout=settings.timeout_seconds, follow_redirects=False
    ) as client:
        config = app.state.settings
        app.state.check_client = HttpCheckResultClient(
            client,
            str(config.checks_base_url) if config.checks_base_url else None,
            config.checks_timeout_seconds,
            config.checks_concurrency,
            failure_threshold=config.http_failure_threshold,
            recovery_seconds=config.http_recovery_seconds,
            connect_timeout=config.http_connect_timeout_seconds,
            pool_timeout=config.http_pool_timeout_seconds,
        )
        if settings.provider == "mock":
            user = CurrentUser(
                settings.mock_user_id,
                frozenset(Role(role.strip())
                          for role in settings.mock_roles.split(",")),
            )
            app.state.identity_provider = MockIdentityProvider(user)
        else:
            app.state.identity_provider = KeycloakIdentityProvider(
                settings, client)
        runner = None
        if config.outbox_enabled:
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
            processor = OutboxProcessor(
                app.state.uow_factory,
                sender,
                lease_seconds=config.outbox_lease_seconds,
                send_timeout_seconds=config.outbox_send_timeout_seconds,
                retry_base_seconds=config.outbox_retry_base_seconds,
                retry_max_seconds=config.outbox_retry_max_seconds,
                transaction_timeout_seconds=config.transaction_timeout_seconds,
            )
            runner = OutboxRunner(
                processor,
                config.outbox_poll_interval_seconds,
                config.outbox_shutdown_timeout_seconds,
            )
            runner.start()
        app.state.outbox_runner = runner
        logger.debug("Lifespan course app startup")
        try:
            yield
        finally:
            try:
                if runner is not None:
                    await runner.stop()
            finally:
                await database.close()
            logger.debug("Lifespan course app shutdown")
