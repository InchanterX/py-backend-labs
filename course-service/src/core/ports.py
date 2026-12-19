from datetime import datetime
from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from src.core import entities as e
from src.core.schemas.courses import Courses


class Repository[T: e.Entity](Protocol):
    async def get(self, entity_id: UUID, *, for_update: bool = False) -> T | None: ...
    async def find(self, *, for_update: bool = False, **filters: object) -> list[T]: ...

    async def add(self, entity: T) -> None: ...
    async def save(self, entity: T) -> None: ...
    async def remove(self, entity_id: UUID) -> None: ...


class OutboxRepository(Repository[e.OutboxMessage], Protocol):
    async def claim_next(
        self, now: datetime, lease_until: datetime, token: UUID, *, max_attempts: int = 5
    ) -> e.OutboxMessage | None:
        """Atomically select and reserve one due message within the UoW."""
        ...


class EventSender(Protocol):
    async def send(self, message: e.OutboxMessage) -> None:
        """Return only once the receiver has accepted the command."""
        ...


@runtime_checkable
class BoundedEventSender(EventSender, Protocol):
    """Sender owns a total deadline, including its queue and network operation."""

    timeout_seconds: float


class PageReader(Protocol):
    async def fetch(self, resource, user, offset, limit, field, descending, filters) -> dict: ...
    async def course_list_revision(self) -> UUID: ...


class CourseListCache(Protocol):
    async def get(self, key: str) -> Courses | None: ...
    async def put(self, key: str, page: Courses) -> None: ...


class UnitOfWork(Protocol):
    pages: PageReader

    async def lock(self, name: str) -> None: ...

    courses: Repository[e.Course]
    enrollments: Repository[e.Enrollment]
    assignments: Repository[e.Assignment]
    submissions: Repository[e.Submission]
    snapshots: Repository[e.SourceSnapshot]
    checks: Repository[e.CheckRun]
    similarities: Repository[e.SimilarityRun]
    reviews: Repository[e.Review]
    outbox: OutboxRepository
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
