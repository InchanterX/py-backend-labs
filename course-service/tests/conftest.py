import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import AuthSettings, Settings
from src.infrastructure.postgres.database import Database
from src.web.app import create_app
from src.web.lifespans import lifespan_app
from src.web.routers import ROUTERS

ROOT = Path(__file__).resolve().parents[1]


def migration_config(url, schema):
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes.update(database_url=url, schema=schema)
    return config


@pytest.fixture
def pg_config():
    url = (
        os.getenv("TEST_DATABASE_URL")
        or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL")
        or "postgresql+asyncpg://course_test:course_test@127.0.0.1:5433/course_service_test"
    )
    parsed = make_url(url)
    if parsed.drivername != "postgresql+asyncpg" or not (parsed.database or "").endswith("_test"):
        pytest.fail(
            "TEST_DATABASE_URL must point to a dedicated PostgreSQL database ending in _test"
        )
    runtime = make_url(
        os.getenv("DATABASE_URL")
        or dotenv_values(ROOT / ".env").get("DATABASE_URL")
        or "postgresql+asyncpg://localhost/course_service"
    )
    if (parsed.host, parsed.port or 5432, parsed.database) == (
        runtime.host,
        runtime.port or 5432,
        runtime.database,
    ):
        pytest.fail("Test and application databases must be different")
    schema = "test_" + uuid4().hex

    async def change_schema(create):
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                verb = f'CREATE SCHEMA "{schema}"' if create else f'DROP SCHEMA "{schema}" CASCADE'
                await connection.execute(text(verb))
        finally:
            await engine.dispose()

    asyncio.run(change_schema(True))
    try:
        command.upgrade(migration_config(url, schema), "head")
        yield url, schema
    finally:
        asyncio.run(change_schema(False))


@pytest.fixture
def database(pg_config):
    url, schema = pg_config
    db = Database(url, schema=schema, null_pool=True, lock_timeout_seconds=2)
    yield db
    asyncio.run(db.close())


@pytest.fixture
def settings(pg_config):
    url, schema = pg_config
    return Settings(
        auth=AuthSettings(provider="mock", _env_file=None),
        database_url=url,
        database_schema=schema,
        _env_file=None,
    )


@pytest.fixture
def app(settings):
    return create_app(settings, ROUTERS, lifespan=lifespan_app)


@pytest.fixture
def app_client(app):
    with TestClient(app) as client:
        yield client
