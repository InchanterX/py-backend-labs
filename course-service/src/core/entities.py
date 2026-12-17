"""Domain records independent of HTTP schemas and persistence libraries."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(kw_only=True)
class Entity:
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass(kw_only=True)
class Course(Entity):
    teacher_id: UUID
    title: str
    description: str | None = None
    status: str = "DRAFT"


@dataclass(kw_only=True)
class Enrollment(Entity):
    course_id: UUID
    student_id: UUID


@dataclass(kw_only=True)
class Assignment(Entity):
    course_id: UUID
    title: str
    submit_limit: int
    date_start: date
    date_end: date
    description: str | None = None
    materials_url: str | None = None


@dataclass(kw_only=True)
class Submission(Entity):
    assignment_id: UUID
    student_id: UUID
    attempt_no: int
    repository_url: str
    submitted_at: datetime = field(default_factory=utcnow)
    status: str = "SUBMITTED"


@dataclass(kw_only=True)
class SourceSnapshot(Entity):
    submission_id: UUID
    storage_url: str
    commit_sha: str
    checksum: str


@dataclass(kw_only=True)
class CheckRun(Entity):
    submission_id: UUID
    snapshot_id: UUID | None = None
    status: str = "PENDING"
    result: dict[str, Any] | None = None
    artifacts_url: str | None = None


@dataclass(kw_only=True)
class SimilarityRun(Entity):
    assignment_id: UUID
    snapshot_ids: tuple[UUID, ...]
    status: str = "PENDING"
    result: dict[str, Any] | None = None
    artifacts_url: str | None = None


@dataclass(kw_only=True)
class Review(Entity):
    submission_id: UUID
    author_id: UUID
    feedback: str
    mark: float


@dataclass(kw_only=True)
class OutboxMessage(Entity):
    aggregate_id: UUID
    event_type: str
    payload: dict[str, Any]
    attempts: int = 0
    next_attempt_at: datetime = field(default_factory=utcnow)
    published_at: datetime | None = None
    stopped_at: datetime | None = None
    lease_until: datetime | None = None
    lease_token: UUID | None = None
    last_error: str | None = None


@dataclass(kw_only=True)
class InboxMessage(Entity):
    payload_hash: str
    processed_at: datetime = field(default_factory=utcnow)


@dataclass(kw_only=True)
class IdempotencyRecord(Entity):
    actor_id: UUID
    method: str
    path: str
    key: UUID
    request_hash: str
    response_status: int
    response_body: dict[str, Any]
