"""Single-process storage with serialized transactions and explicit commit."""

import asyncio
from copy import deepcopy
from types import TracebackType
from typing import Any, Self
from uuid import UUID

from src.core import entities as e
from src.core.ports import StorageConflictError


class MemoryStore:
    def __init__(self):
        self.tables: dict[str, dict[UUID, Any]] = {}
        self.lock = asyncio.Lock()


class MemoryRepository[T: e.Entity]:
    def __init__(self, uow: "MemoryUnitOfWork", table: str):
        self.uow = uow
        self.table = table

    def _rows(self) -> dict[UUID, T]:
        self.uow.ensure_active()
        return self.uow.tables.setdefault(self.table, {})

    async def get(self, entity_id: UUID) -> T | None:
        return deepcopy(self._rows().get(entity_id))

    async def find(self, **filters: object) -> list[T]:
        return deepcopy(
            [
                row
                for row in self._rows().values()
                if all(getattr(row, key) == value for key, value in filters.items())
            ]
        )

    async def add(self, entity: T) -> None:
        rows = self._rows()
        if entity.id in rows:
            raise StorageConflictError(str(entity.id))
        rows[entity.id] = deepcopy(entity)

    async def save(self, entity: T) -> None:
        rows = self._rows()
        if entity.id not in rows:
            raise KeyError(entity.id)
        rows[entity.id] = deepcopy(entity)

    async def remove(self, entity_id: UUID) -> None:
        del self._rows()[entity_id]


class MemoryUnitOfWork:
    def __init__(self, store: MemoryStore):
        self.store = store
        self.tables: dict[str, dict[UUID, Any]] = {}
        self._active = False
        self.courses: MemoryRepository[e.Course] = MemoryRepository(
            self, "courses")
        self.enrollments: MemoryRepository[e.Enrollment] = MemoryRepository(
            self, "enrollments")
        self.assignments: MemoryRepository[e.Assignment] = MemoryRepository(
            self, "assignments")
        self.submissions: MemoryRepository[e.Submission] = MemoryRepository(
            self, "submissions")
        self.snapshots: MemoryRepository[e.SourceSnapshot] = MemoryRepository(
            self, "snapshots")
        self.checks: MemoryRepository[e.CheckRun] = MemoryRepository(
            self, "checks")
        self.similarities: MemoryRepository[e.SimilarityRun] = MemoryRepository(
            self, "similarities"
        )
        self.reviews: MemoryRepository[e.Review] = MemoryRepository(
            self, "reviews")
        self.outbox: MemoryRepository[e.OutboxMessage] = MemoryRepository(
            self, "outbox")
        self.inbox: MemoryRepository[e.InboxMessage] = MemoryRepository(
            self, "inbox")
        self.idempotency: MemoryRepository[e.IdempotencyRecord] = MemoryRepository(
            self, "idempotency"
        )

    def ensure_active(self) -> None:
        if not self._active:
            raise RuntimeError("Unit of Work must be used inside async with")

    async def __aenter__(self) -> Self:
        if self._active:
            raise RuntimeError("Unit of Work is already active")
        await self.store.lock.acquire()
        try:
            self.tables = deepcopy(self.store.tables)
            self._active = True
        except BaseException:
            self.store.lock.release()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            await self.rollback()
        finally:
            self._active = False
            self.tables = {}
            self.store.lock.release()

    async def commit(self) -> None:
        self.ensure_active()
        self.store.tables = deepcopy(self.tables)

    async def rollback(self) -> None:
        self.ensure_active()
        self.tables = deepcopy(self.store.tables)
