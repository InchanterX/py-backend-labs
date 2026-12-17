"""Persistence ports; only UnitOfWork owns the transaction boundary."""

from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from src.core import entities as e


class Repository[T: e.Entity](Protocol):
    async def get(self, entity_id: UUID) -> T | None: ...
    async def find(self, **filters: object) -> list[T]: ...
    async def add(self, entity: T) -> None: ...
    async def save(self, entity: T) -> None: ...
    async def remove(self, entity_id: UUID) -> None: ...


class UnitOfWork(Protocol):
    courses: Repository[e.Course]
    enrollments: Repository[e.Enrollment]
    assignments: Repository[e.Assignment]
    submissions: Repository[e.Submission]
    snapshots: Repository[e.SourceSnapshot]
    checks: Repository[e.CheckRun]
    similarities: Repository[e.SimilarityRun]
    reviews: Repository[e.Review]
    outbox: Repository[e.OutboxMessage]
    inbox: Repository[e.InboxMessage]
    idempotency: Repository[e.IdempotencyRecord]

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> UnitOfWork: ...


class StorageConflictError(Exception):
    """An insert duplicates an existing identity."""


class CheckResultClient(Protocol):
    async def fetch_result(self, run_id: UUID) -> dict: ...
