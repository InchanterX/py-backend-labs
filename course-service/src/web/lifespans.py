import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from src.core.identity import CurrentUser, Role
from src.infrastructure.checks import HttpCheckResultClient
from src.infrastructure.identity import KeycloakIdentityProvider, MockIdentityProvider
from src.infrastructure.memory import MemoryStore, MemoryUnitOfWork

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
    store = MemoryStore()
    app.state.uow_factory = lambda: MemoryUnitOfWork(store)
    async with httpx.AsyncClient(
        timeout=settings.timeout_seconds, follow_redirects=False
    ) as client:
        config = app.state.settings
        app.state.check_client = HttpCheckResultClient(
            client,
            str(config.checks_base_url) if config.checks_base_url else None,
            config.checks_timeout_seconds,
            config.checks_concurrency,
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
        logger.debug("Lifespan course app startup")
        try:
            yield
        finally:
            logger.debug("Lifespan course app shutdown")
