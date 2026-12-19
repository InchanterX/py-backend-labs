# SQLAlchemy func builds callable SQL expressions dynamically.
# pylint: disable=not-callable
"""PostgreSQL persistence models, separate from domain and API models."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(AsyncAttrs, DeclarativeBase):
    pass


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())


class Course(Record, Base):
    __tablename__ = "courses"
    teacher_id: Mapped[UUID] = mapped_column(index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    assignments: Mapped[list["Assignment"]] = relationship(
        back_populates="course", lazy="raise")
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT','ACTIVE','CLOSED')",
                        name="ck_course_status"),
        CheckConstraint("length(title) BETWEEN 15 AND 255",
                        name="ck_course_title"),
        CheckConstraint(
            "description IS NULL OR length(description) BETWEEN 32 AND 4096",
            name="ck_course_description",
        ),
    )


class CourseListRevision(Base):
    __tablename__ = "course_list_revision"
    singleton: Mapped[bool] = mapped_column(primary_key=True)
    version: Mapped[UUID] = mapped_column()
    __table_args__ = (CheckConstraint(
        "singleton", name="ck_course_list_revision_singleton"),)


class Enrollment(Record, Base):
    __tablename__ = "enrollments"
    course_id: Mapped[UUID] = mapped_column(
        ForeignKey("courses.id"), index=True)
    student_id: Mapped[UUID] = mapped_column(index=True)
    __table_args__ = (UniqueConstraint(
        "course_id", "student_id", name="uq_enrollment"),)


class Assignment(Record, Base):
    __tablename__ = "assignments"
    course_id: Mapped[UUID] = mapped_column(
        ForeignKey("courses.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    submit_limit: Mapped[int] = mapped_column(Integer)
    date_start: Mapped[date] = mapped_column(Date)
    date_end: Mapped[date] = mapped_column(Date)
    materials_url: Mapped[str | None] = mapped_column(Text)
    course: Mapped["Course"] = relationship(
        back_populates="assignments", lazy="raise")
    __table_args__ = (
        CheckConstraint("date_end >= date_start", name="ck_assignment_dates"),
        CheckConstraint("submit_limit BETWEEN 3 AND 10",
                        name="ck_assignment_limit"),
        CheckConstraint("length(title) >= 1", name="ck_assignment_title"),
    )


class Submission(Record, Base):
    __tablename__ = "submissions"
    assignment_id: Mapped[UUID] = mapped_column(
        ForeignKey("assignments.id"), index=True)
    student_id: Mapped[UUID] = mapped_column(index=True)
    attempt_no: Mapped[int] = mapped_column(Integer)
    repository_url: Mapped[str] = mapped_column(Text)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    __table_args__ = (
        UniqueConstraint("assignment_id", "student_id",
                         "attempt_no", name="uq_submission_attempt"),
        CheckConstraint("attempt_no >= 1", name="ck_submission_attempt"),
        CheckConstraint(
            "status IN ('SUBMITTED','PROCESSING','COMPLETED','FAILED')", name="ck_submission_status"
        ),
    )


class SourceSnapshot(Record, Base):
    __tablename__ = "snapshots"
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), unique=True)
    storage_url: Mapped[str] = mapped_column(Text)
    commit_sha: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint(
        "id", "submission_id", name="uq_snapshot_submission"),)


class CheckRun(Record, Base):
    __tablename__ = "checks"
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), index=True)
    snapshot_id: Mapped[UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    artifacts_url: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "submission_id"],
            ["snapshots.id", "snapshots.submission_id"],
            name="fk_check_snapshot",
        ),
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','COMPLETED','FAILED')", name="ck_check_status"
        ),
        Index(
            "uq_check_active",
            "submission_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING','PROCESSING')"),
        ),
    )


class SimilarityRun(Record, Base):
    __tablename__ = "similarities"
    assignment_id: Mapped[UUID] = mapped_column(
        ForeignKey("assignments.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    artifacts_url: Mapped[str | None] = mapped_column(Text)
    snapshot_links: Mapped[list["SimilarityRunSnapshot"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="SimilarityRunSnapshot.position"
    )
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','COMPLETED','FAILED')", name="ck_similarity_status"
        ),
    )


class Review(Record, Base):
    __tablename__ = "reviews"
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("submissions.id"), index=True)
    author_id: Mapped[UUID] = mapped_column()
    feedback: Mapped[str] = mapped_column(Text)
    mark: Mapped[float] = mapped_column(Float)
    __table_args__ = (CheckConstraint(
        "mark BETWEEN 10 AND 100", name="ck_review_mark"),)


class OutboxMessage(Record, Base):
    __tablename__ = "outbox"
    aggregate_id: Mapped[UUID] = mapped_column()
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(128))
    __table_args__ = (
        CheckConstraint(
            "published_at IS NULL OR stopped_at IS NULL", name="ck_outbox_terminal"),
        CheckConstraint("attempts >= 0", name="ck_outbox_attempts"),
        CheckConstraint(
            "(lease_until IS NULL) = (lease_token IS NULL)", name="ck_outbox_lease"),
        Index(
            "ix_outbox_due",
            "next_attempt_at",
            "created_at",
            postgresql_where=text(
                "published_at IS NULL AND stopped_at IS NULL"),
        ),
    )


class InboxMessage(Record, Base):
    __tablename__ = "inbox"
    payload_hash: Mapped[str] = mapped_column(String(64))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IdempotencyRecord(Record, Base):
    __tablename__ = "idempotency"
    actor_id: Mapped[UUID] = mapped_column()
    method: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(512))
    key: Mapped[UUID] = mapped_column()
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("actor_id", "method", "path",
                         "key", name="uq_idempotency"),
        CheckConstraint("response_status BETWEEN 200 AND 299",
                        name="ck_idempotency_success"),
    )


class SimilarityRunSnapshot(Base):
    __tablename__ = "similarity_run_snapshots"
    similarity_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("similarities.id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_id: Mapped[UUID] = mapped_column(
        ForeignKey("snapshots.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("similarity_run_id", "position",
                         name="uq_similarity_position"),
    )


Index("ix_course_listing", Course.created_at, Course.id)
Index("ix_assignment_listing", Assignment.course_id,
      Assignment.created_at, Assignment.id)
Index("ix_enrollment_listing", Enrollment.course_id,
      Enrollment.created_at, Enrollment.student_id)
Index(
    "ix_submission_listing",
    Submission.assignment_id,
    Submission.student_id,
    Submission.submitted_at,
    Submission.id,
)
Index("ix_review_listing", Review.submission_id, Review.created_at, Review.id)
Index("ix_check_listing", CheckRun.submission_id,
      CheckRun.created_at, CheckRun.id)
Index(
    "ix_similarity_listing", SimilarityRun.assignment_id, SimilarityRun.created_at, SimilarityRun.id
)
