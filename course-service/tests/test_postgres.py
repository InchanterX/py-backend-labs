import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import event, select
from sqlalchemy.orm import lazyload, selectinload

from src.core import entities as e
from src.core.identity import CurrentUser, Role
from src.core.ports import StorageConflictError
from src.infrastructure.postgres import models as m
from src.infrastructure.postgres.database import Database
from tests.conftest import migration_config


async def test_commit_rollback_detachment_and_restart(database, pg_config):
    row = e.Course(teacher_id=uuid4(), title="Python backend course")
    message = e.OutboxMessage(
        aggregate_id=row.id, event_type="Created", payload={})
    async with database() as uow:
        await uow.courses.add(row)
        await uow.outbox.add(message)
        await uow.commit()
    row.title = "external mutation"
    url, schema = pg_config
    restarted = Database(url, schema=schema, null_pool=True)
    try:
        async with restarted() as uow:
            saved = await uow.courses.get(row.id)
            assert saved.title == "Python backend course"
            saved.title = "uncommitted mutation"
            assert (await uow.courses.get(row.id)).title != saved.title
        with pytest.raises(ValueError):
            async with restarted() as uow:
                saved.title = "rolled back course"
                await uow.courses.save(saved)
                await uow.outbox.remove(message.id)
                raise ValueError("failure")
        async with restarted() as uow:
            assert (await uow.courses.get(row.id)).title == "Python backend course"
            assert await uow.outbox.get(message.id) is not None
    finally:
        await restarted.close()


async def test_no_implicit_commit_and_inactive_access(database):
    uow = database()
    row = e.Course(teacher_id=uuid4(), title="Python backend course")
    async with uow:
        await uow.courses.add(row)
        with pytest.raises(RuntimeError):
            await uow.__aenter__()
    with pytest.raises(RuntimeError):
        await uow.courses.get(row.id)
    async with database() as uow:
        assert await uow.courses.get(row.id) is None


async def test_concurrent_row_updates_and_cancelled_waiter(database):
    row = e.Course(teacher_id=uuid4(), title="Python backend course")
    async with database() as uow:
        await uow.courses.add(row)
        await uow.commit()

    async def append():
        async with database() as uow:
            saved = await uow.courses.get(row.id, for_update=True)
            await asyncio.sleep(0)
            saved.title += "!"
            await uow.courses.save(saved)
            await uow.commit()

    await asyncio.gather(append(), append())
    async with database() as holding:
        assert (await holding.courses.get(row.id, for_update=True)).title.endswith("!!")
        waiter = asyncio.create_task(append())
        await asyncio.sleep(0.02)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
    await asyncio.wait_for(append(), 1)


async def test_database_constraints_even_without_use_cases(database):
    course = e.Course(teacher_id=uuid4(), title="Python backend course")
    async with database() as uow:
        await uow.courses.add(course)
        enrollment = e.Enrollment(course_id=course.id, student_id=uuid4())
        await uow.enrollments.add(enrollment)
        await uow.commit()
    for row in [
        e.Enrollment(course_id=course.id, student_id=enrollment.student_id),
        e.Enrollment(course_id=uuid4(), student_id=uuid4()),
        e.Course(teacher_id=uuid4(), title="short"),
        e.Assignment(
            course_id=course.id,
            title="Lab",
            submit_limit=1,
            date_start=e.utcnow().date(),
            date_end=e.utcnow().date(),
        ),
        e.Assignment(
            course_id=course.id,
            title="Lab",
            submit_limit=3,
            date_start=e.utcnow().date(),
            date_end=e.utcnow().date() - timedelta(days=1),
        ),
    ]:
        name = (
            "enrollments"
            if isinstance(row, e.Enrollment)
            else "courses" if isinstance(row, e.Course) else "assignments"
        )
        with pytest.raises(StorageConflictError):
            async with database() as uow:
                await getattr(uow, name).add(row)
    with pytest.raises(StorageConflictError):
        async with database() as uow:
            await uow.courses.remove(course.id)


async def test_skip_locked_uses_independent_transactions(database):
    rows = [
        e.OutboxMessage(aggregate_id=uuid4(), event_type="Created", payload={}) for _ in range(2)
    ]
    async with database() as uow:
        for row in rows:
            await uow.outbox.add(row)
        await uow.commit()
    async with database() as first:
        now = e.utcnow()
        selected = await first.outbox.claim_next(now, now + timedelta(seconds=30), uuid4())
        async with database() as second:
            other = await second.outbox.claim_next(now, now + timedelta(seconds=30), uuid4())
            assert selected.id != other.id
            await second.commit()
        await first.commit()


def test_migration_upgrade_downgrade_and_model_parity(pg_config):
    url, schema = pg_config
    config = migration_config(url, schema)
    command.check(config)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)


async def test_n_plus_one_detection_and_selectinload(database):
    async with database() as uow:
        for _ in range(4):
            course = e.Course(teacher_id=uuid4(),
                              title="Python backend course")
            await uow.courses.add(course)
            await uow.assignments.add(
                e.Assignment(
                    course_id=course.id,
                    title="Lab",
                    submit_limit=3,
                    date_start=e.utcnow().date(),
                    date_end=e.utcnow().date(),
                )
            )
        await uow.commit()
    queries = []

    def capture(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with database.sessions() as session:
            courses = (
                await session.scalars(select(m.Course).options(lazyload(m.Course.assignments)))
            ).all()
            # Teaching example only: implicit lazy loads inside SQLAlchemy's greenlet.
            counts = await session.run_sync(lambda _: [len(row.assignments) for row in courses])
            assert counts == [1, 1, 1, 1]
        assert len(queries) == 5
        queries.clear()
        async with database.sessions() as session:
            courses = (
                await session.scalars(select(m.Course).options(selectinload(m.Course.assignments)))
            ).all()
            assert [len(row.assignments) for row in courses] == [1, 1, 1, 1]
        assert len(queries) == 2
        queries.clear()
        async with database() as uow:
            page = await uow.pages.fetch(
                "courses",
                CurrentUser(uuid4(), frozenset({Role.ADMIN})),
                1,
                2,
                "created_at",
                True,
                {},
            )
        assert page["pagination"] == {"offset": 1, "limit": 2, "total": 4}
        assert len(page["data"]) == 2
        # SQL visibility and pagination remain two SELECTs, independent of row count.
        # Includes transaction-local lock_timeout configuration.
        assert len(queries) == 3
    finally:
        event.remove(database.engine.sync_engine,
                     "before_cursor_execute", capture)


async def test_attempt_active_run_snapshot_and_idempotency_uniques(database):
    course = e.Course(teacher_id=uuid4(),
                      title="Python backend course", status="ACTIVE")
    assignment = e.Assignment(
        course_id=course.id,
        title="Lab",
        submit_limit=3,
        date_start=e.utcnow().date(),
        date_end=e.utcnow().date(),
    )
    student = uuid4()
    submission = e.Submission(
        assignment_id=assignment.id,
        student_id=student,
        attempt_no=1,
        repository_url="https://repo.test/source",
    )
    other = e.Submission(
        assignment_id=assignment.id,
        student_id=student,
        attempt_no=2,
        repository_url="https://repo.test/source",
    )
    snapshot = e.SourceSnapshot(
        submission_id=submission.id,
        storage_url="https://storage.test/source",
        commit_sha="abc",
        checksum="checksum",
    )
    record = e.IdempotencyRecord(
        actor_id=student,
        method="POST",
        path="/api/v1/submissions",
        key=uuid4(),
        request_hash="hash",
        response_status=201,
        response_body={},
    )
    async with database() as uow:
        await uow.courses.add(course)
        await uow.assignments.add(assignment)
        await uow.submissions.add(submission)
        await uow.submissions.add(other)
        await uow.snapshots.add(snapshot)
        await uow.checks.add(e.CheckRun(submission_id=submission.id))
        await uow.idempotency.add(record)
        await uow.commit()
    from dataclasses import replace

    cases = [
        ("submissions", replace(submission, id=uuid4())),
        ("checks", e.CheckRun(submission_id=submission.id)),
        ("snapshots", replace(snapshot, id=uuid4())),
        ("checks", e.CheckRun(submission_id=other.id, snapshot_id=snapshot.id)),
        ("idempotency", replace(record, id=uuid4())),
        (
            "reviews",
            e.Review(
                submission_id=submission.id, author_id=course.teacher_id, feedback="bad", mark=101
            ),
        ),
    ]
    for name, row in cases:
        with pytest.raises(StorageConflictError):
            async with database() as uow:
                await getattr(uow, name).add(row)


async def test_submission_rechecks_dates_after_waiting_on_course_lock(database):
    from src.core.errors import DomainError
    from src.core.services.submissions import SubmissionsService

    course = e.Course(teacher_id=uuid4(),
                      title="Python backend course", status="ACTIVE")
    assignment = e.Assignment(
        course_id=course.id,
        title="Lab",
        submit_limit=3,
        date_start=e.utcnow().date() - timedelta(days=2),
        date_end=e.utcnow().date() + timedelta(days=1),
    )
    student = CurrentUser(uuid4(), frozenset({Role.STUDENT}))
    async with database() as uow:
        await uow.courses.add(course)
        await uow.assignments.add(assignment)
        await uow.enrollments.add(e.Enrollment(course_id=course.id, student_id=student.user_id))
        await uow.commit()
    async with database() as holding:
        await holding.courses.get(course.id, for_update=True)
        assignment.date_end = e.utcnow().date() - timedelta(days=1)
        await holding.assignments.save(assignment)
        task = asyncio.create_task(
            SubmissionsService(database, student).create(
                {"assignment_id": assignment.id,
                    "repository_url": "https://repo.test/source"},
                uuid4(),
            )
        )
        await asyncio.sleep(0.02)
        assert not task.done()
        await holding.commit()
    with pytest.raises(DomainError) as error:
        await task
    assert error.value.code == "SUBMISSION_WINDOW_CLOSED"
    async with database() as uow:
        assert await uow.submissions.find() == []


def test_database_configuration_and_secret_redaction(monkeypatch):
    from pydantic import ValidationError

    from src.core.config import AuthSettings, Settings

    auth = AuthSettings(provider="mock", _env_file=None)
    with pytest.raises(ValidationError):
        Settings(auth=auth, database_url="sqlite+aiosqlite:///test.db",
                 _env_file=None)
    monkeypatch.setenv("POSTGRES_PASSWORD", "unused_secret")
    config = Settings(
        auth=auth,
        database_url="postgresql+asyncpg://user:db_secret@localhost/course_service",
        _env_file=None,
    )
    assert "db_secret" not in repr(config)
    assert "db_secret" not in config.model_dump_json()
    assert not hasattr(config, "postgres_password")
