import logging
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI

from src.core.identity import CurrentUser, Role
from src.infrastructure.checks import HttpCheckResultClient
from src.infrastructure.identity import KeycloakIdentityProvider, MockIdentityProvider
from src.infrastructure.outbox_worker import OutboxRunner, build_outbox_processor
from src.infrastructure.postgres.database import Database
from src.infrastructure.redis import RedisCourseListCache, RedisRateLimiter, create_redis

logger = logging.getLogger(__name__)

# contextmanager and asynccontextmanager transform function to a contextmanager (as with for
# example)
# so the begining and the end will be guaranted to be executed.
# Async manager used for async functions with async body.


@asynccontextmanager
async def lifespan_service_router(_app: FastAPI):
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
    async with AsyncExitStack() as stack:
        stack.push_async_callback(database.close)
        client = await stack.enter_async_context(
            httpx.AsyncClient(timeout=settings.timeout_seconds,
                              follow_redirects=False)
        )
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
        if config.cache_enabled or config.rate_limit_enabled:
            redis = await stack.enter_async_context(create_redis(config))
            if config.cache_enabled:
                app.state.course_list_cache = RedisCourseListCache(
                    redis, config)
            if config.rate_limit_enabled:
                app.state.rate_limiter = RedisRateLimiter(redis, config)
        runner = None
        if config.outbox_enabled and config.outbox_mode == "local":
            runner = OutboxRunner(
                build_outbox_processor(config, database, client),
                config.outbox_poll_interval_seconds,
                config.outbox_shutdown_timeout_seconds,
            )
            runner.start()
            stack.push_async_callback(runner.stop)
        app.state.outbox_runner = runner
        logger.debug("Lifespan course app startup")
        try:
            yield
        finally:
            logger.debug("Lifespan course app shutdown")
