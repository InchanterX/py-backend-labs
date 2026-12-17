import asyncio
import os
import re

from alembic import context
from dotenv import dotenv_values
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.infrastructure.postgres.models import Base

config = context.config
values = dotenv_values(".env")
url = (
    config.attributes.get("database_url") or os.getenv(
        "DATABASE_URL") or values.get("DATABASE_URL")
)
schema = (
    config.attributes.get("schema")
    or os.getenv("DATABASE_SCHEMA")
    or values.get("DATABASE_SCHEMA")
    or "public"
)
if not url or not url.startswith("postgresql+asyncpg://"):
    raise RuntimeError("DATABASE_URL must use postgresql+asyncpg")
if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
    raise RuntimeError("Invalid DATABASE_SCHEMA")
target_metadata = Base.metadata


def migrate(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=schema,
        compare_type=True,
        include_object=lambda obj, name, kind, reflected, compare_to: name != "alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        connect_args={"server_settings": {
            "search_path": f'"{schema}",public'}},
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        version_table_schema=schema,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(online())
