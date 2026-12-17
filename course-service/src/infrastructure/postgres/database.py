"""Engine ownership and PostgreSQL Unit of Work."""

import hashlib
from dataclasses import asdict, fields
from datetime import datetime
from typing import Any, Self
from uuid import UUID

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core import entities as e
from src.core.errors import DomainError
from src.core.ports import OutboxRepository
from src.core.ports import PageReader as PageReaderPort
from src.core.ports import Repository, StorageConflictError, UnitOfWork
from src.infrastructure.postgres import models as m

MAPPING = {
    name: (getattr(m, cls), getattr(e, cls))
    for name, cls in {
        "courses": "Course",
        "enrollments": "Enrollment",
        "assignments": "Assignment",
        "submissions": "Submission",
        "snapshots": "SourceSnapshot",
        "checks": "CheckRun",
        "similarities": "SimilarityRun",
        "reviews": "Review",
        "outbox": "OutboxMessage",
        "inbox": "InboxMessage",
        "idempotency": "IdempotencyRecord",
    }.items()
}


def translate(exc: DBAPIError) -> Exception:
    if isinstance(exc, IntegrityError):
        return StorageConflictError("Database constraint conflict")
    if getattr(exc.orig, "sqlstate", None) in {"55P03", "40P01", "40001", "57014"}:
        return DomainError(409, "CONCURRENT_MODIFICATION", "Concurrent operation; retry request")
    return DomainError(503, "DATABASE_UNAVAILABLE", "Database operation failed")


def domain(row, entity):
    values = {f.name: getattr(row, f.name)
              for f in fields(entity) if f.name != "snapshot_ids"}
    if entity is e.SimilarityRun:
        values["snapshot_ids"] = tuple(
            link.snapshot_id for link in row.snapshot_links)
    return entity(**values)


class SqlRepository:
    def __init__(self, uow, name):
        self.uow = uow
        self.model, self.entity = MAPPING[name]

    async def get(self, entity_id, *, for_update=False):
        statement = (
            select(self.model)
            .where(self.model.id == entity_id)
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        row = (await self.uow.execute(statement)).scalar_one_or_none()
        return domain(row, self.entity) if row is not None else None

    async def find(self, *, for_update=False, **filters):
        statement = (
            select(self.model).filter_by(
                **filters).execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return [domain(row, self.entity) for row in (await self.uow.execute(statement)).scalars()]

    async def add(self, entity):
        data = asdict(entity)
        snapshot_ids = data.pop("snapshot_ids", None)
        row = self.model(**data)
        if snapshot_ids is not None:
            row.snapshot_links = [
                m.SimilarityRunSnapshot(snapshot_id=value, position=i)
                for i, value in enumerate(snapshot_ids)
            ]
        self.uow.session.add(row)
        await self.uow.flush()

    async def save(self, entity):
        data = asdict(entity)
        data.pop("snapshot_ids", None)  # immutable selection of snapshots
        result = await self.uow.execute(
            update(self.model).where(self.model.id == entity.id).values(**data)
        )
        if result.rowcount != 1:
            raise KeyError(entity.id)

    async def remove(self, entity_id):
        result = await self.uow.execute(delete(self.model).where(self.model.id == entity_id))
        if result.rowcount != 1:
            raise KeyError(entity_id)


class SqlOutboxRepository(SqlRepository):
    async def claim_next(self, now: datetime, lease_until: datetime, token: UUID):
        statement = (
            select(m.OutboxMessage)
            .where(
                m.OutboxMessage.published_at.is_(None),
                m.OutboxMessage.stopped_at.is_(None),
                m.OutboxMessage.next_attempt_at <= now,
                (m.OutboxMessage.lease_until.is_(None) |
                 (m.OutboxMessage.lease_until <= now)),
            )
            .order_by(
                m.OutboxMessage.next_attempt_at, m.OutboxMessage.created_at, m.OutboxMessage.id
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = (await self.uow.execute(statement)).scalar_one_or_none()
        if row is None:
            return None
        row.lease_until, row.lease_token = lease_until, token
        row.attempts += 1
        row.updated_at = now
        await self.uow.flush()
        return domain(row, e.OutboxMessage)

    async def get(self, entity_id, *, for_update=True):
        return await super().get(entity_id, for_update=for_update)


class SqlUnitOfWork:
    courses: Repository[e.Course]
    enrollments: Repository[e.Enrollment]
    assignments: Repository[e.Assignment]
    submissions: Repository[e.Submission]
    snapshots: Repository[e.SourceSnapshot]
    checks: Repository[e.CheckRun]
    similarities: Repository[e.SimilarityRun]
    reviews: Repository[e.Review]
    inbox: Repository[e.InboxMessage]
    idempotency: Repository[e.IdempotencyRecord]
    outbox: OutboxRepository
    pages: PageReaderPort

    def __init__(self, sessions, lock_timeout_seconds=5):
        self.sessions = sessions
        self.lock_timeout_seconds = lock_timeout_seconds
        self._session: AsyncSession | None = None
        for name in MAPPING:
            cls = SqlOutboxRepository if name == "outbox" else SqlRepository
            setattr(self, name, cls(self, name))
        from src.infrastructure.postgres.queries import PageReader

        self.pages = PageReader(self)

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("Unit of Work must be used inside async with")
        return self._session

    async def __aenter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("Unit of Work is already active")
        self._session = self.sessions()
        try:
            await self.session.begin()
            await self.execute(
                text("SELECT set_config('lock_timeout', :timeout, true)"),
                {"timeout": f"{int(self.lock_timeout_seconds * 1000)}ms"},
            )
        except BaseException:
            await self.session.close()
            self._session = None
            raise
        return self

    def ensure_active(self):
        if self._session is None:
            raise RuntimeError("Unit of Work must be used inside async with")

    async def __aexit__(self, exc_type, exc, tb):
        try:
            await self.rollback()
        finally:
            await self.session.close()
            self._session = None

    async def execute(self, statement, params=None):
        self.ensure_active()
        try:
            return await self.session.execute(statement, params or {})
        except DBAPIError as exc:
            raise translate(exc) from exc

    async def flush(self):
        self.ensure_active()
        try:
            await self.session.flush()
        except DBAPIError as exc:
            raise translate(exc) from exc

    async def commit(self):
        self.ensure_active()
        try:
            await self.session.commit()
        except DBAPIError as exc:
            raise translate(exc) from exc

    async def rollback(self):
        self.ensure_active()
        await self.session.rollback()

    async def lock(self, name: str):
        key = int.from_bytes(hashlib.sha256(name.encode()).digest()[
                             :8], "big", signed=True)
        await self.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


class Database:
    def __init__(
        self,
        url,
        *,
        schema="public",
        pool_size=5,
        max_overflow=5,
        lock_timeout_seconds=5,
        null_pool=False,
    ):
        options: dict[str, Any] = {
            "connect_args": {"server_settings": {"search_path": f'"{schema}",public'}}
        }
        if null_pool:
            options["poolclass"] = NullPool
        else:
            options.update(pool_size=pool_size,
                           max_overflow=max_overflow, pool_pre_ping=True)
        self.engine = create_async_engine(url, **options)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.lock_timeout_seconds = lock_timeout_seconds

    def __call__(self) -> UnitOfWork:
        return SqlUnitOfWork(self.sessions, self.lock_timeout_seconds)

    async def close(self):
        await self.engine.dispose()
