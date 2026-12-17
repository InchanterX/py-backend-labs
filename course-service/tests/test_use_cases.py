import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest

from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import CurrentUser, Role
from src.core.services.checks import ChecksService
from src.core.services.submissions import SubmissionsService
from src.infrastructure.checks import HttpCheckResultClient
from src.infrastructure.postgres.database import SqlRepository


@pytest.fixture
async def context(database):
    teacher = CurrentUser(uuid4(), frozenset({Role.PROFESSOR}))
    student = CurrentUser(uuid4(), frozenset({Role.STUDENT}))
    course = e.Course(title="Python backend course",
                      teacher_id=teacher.user_id, status="ACTIVE")
    assignment = e.Assignment(
        course_id=course.id,
        title="Lab",
        submit_limit=3,
        date_start=e.utcnow().date() - timedelta(days=1),
        date_end=e.utcnow().date() + timedelta(days=1),
    )

    factory = database

    async with factory() as uow:
        await uow.courses.add(course)
        await uow.assignments.add(assignment)
        await uow.enrollments.add(e.Enrollment(course_id=course.id, student_id=student.user_id))
        await uow.commit()
    return factory, teacher, student, assignment


async def test_concurrent_idempotency_and_attempt_limit(context):
    factory, _, student, assignment = context
    service = SubmissionsService(factory, student)
    data = {"assignment_id": assignment.id,
            "repository_url": "https://repo.test/source"}
    key = uuid4()
    same = await asyncio.gather(*(service.create(data, key) for _ in range(8)))
    assert len({r["id"] for r in same}) == 1
    results = await asyncio.gather(
        *(service.create(data, uuid4()) for _ in range(8)), return_exceptions=True
    )
    assert sum(isinstance(r, dict) for r in results) == 2
    assert all(r.code == "SUBMISSION_LIMIT_REACHED" for r in results if isinstance(
        r, DomainError))
    async with factory() as uow:
        assert sorted(r.attempt_no for r in await uow.submissions.find()) == [1, 2, 3]
        assert (
            len(await uow.checks.find())
            == len(await uow.outbox.find())
            == len(await uow.idempotency.find())
            == 3
        )


async def test_failure_rolls_back_whole_submission(context, monkeypatch):
    factory, _, student, assignment = context
    original = SqlRepository.add

    async def failing(self, entity):
        if self.model.__tablename__ == "outbox":
            raise RuntimeError("write failed")
        await original(self, entity)

    monkeypatch.setattr(SqlRepository, "add", failing)
    with pytest.raises(RuntimeError):
        await SubmissionsService(factory, student).create(
            {"assignment_id": assignment.id,
                "repository_url": "https://repo.test/source"}, uuid4()
        )
    async with factory() as uow:
        for repo in [uow.submissions, uow.checks, uow.outbox, uow.idempotency]:
            assert await repo.find() == []


async def test_lock_timeout_and_closed_window(context):
    factory, _, student, assignment = context
    service = SubmissionsService(factory, student, timeout=1)
    data = {"assignment_id": assignment.id,
            "repository_url": "https://repo.test/source"}
    factory.lock_timeout_seconds = 0.01
    async with factory() as holding:
        await holding.courses.get(assignment.course_id, for_update=True)
        with pytest.raises(DomainError) as error:
            await service.create(data, uuid4())
        assert error.value.code == "CONCURRENT_MODIFICATION"
    async with factory() as uow:
        assignment.date_end = e.utcnow().date() - timedelta(days=1)
        await uow.assignments.save(assignment)
        await uow.commit()
    with pytest.raises(DomainError) as error:
        await service.create(data, uuid4())
    assert error.value.code == "SUBMISSION_WINDOW_CLOSED"


async def test_async_refresh_releases_transaction_and_checks_results(context):
    factory, teacher, student, assignment = context
    submission = await SubmissionsService(factory, student).create(
        {"assignment_id": assignment.id,
            "repository_url": "https://repo.test/source"}, uuid4()
    )
    async with factory() as uow:
        run = (await uow.checks.find())[0]
    snapshot = {
        "id": str(uuid4()),
        "submission_id": submission["id"],
        "storage_url": "https://storage.test/source",
        "commit_sha": "abc",
        "checksum": "sha256:test",
        "created_at": e.utcnow().isoformat(),
    }

    async def respond(request):
        # If refresh still held its transaction, this would time out/deadlock.
        async with asyncio.timeout(1), factory() as uow:
            assert len(await uow.submissions.find()) == 1
        return httpx.Response(
            200, json={"status": "COMPLETED", "result": {"passed": True}, "snapshot": snapshot}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = HttpCheckResultClient(http, "https://checks.test", timeout=2)
        service = ChecksService(factory, teacher)
        result = await service.refresh(run.id, client)
        assert result.status == "COMPLETED"
        await service.refresh(run.id, client)
        with pytest.raises(DomainError):
            await service.apply_result(run.id, {"status": "FAILED"})
        assert (await service.apply_result(run.id, {"status": "PROCESSING"})).status == "COMPLETED"
    async with factory() as uow:
        assert (await uow.submissions.get(UUID(submission["id"]))).status == "COMPLETED"
        assert len(await uow.snapshots.find()) == 1


@pytest.mark.parametrize(
    "mode,status",
    [
        ("timeout", 504),
        ("connection", 503),
        ("503", 503),
        ("400", 502),
        ("json", 502),
        ("schema", 502),
        ("missing", 503),
    ],
)
async def test_external_failures(mode, status):
    def respond(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("timeout")
        if mode == "connection":
            raise httpx.ConnectError("offline")
        if mode.isdigit():
            return httpx.Response(int(mode))
        if mode == "json":
            return httpx.Response(200, text="broken")
        return httpx.Response(200, json={"status": "INVALID"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = HttpCheckResultClient(
            http, None if mode == "missing" else "https://checks.test")
        with pytest.raises(DomainError) as error:
            await client.fetch_result(uuid4())
        assert error.value.status == status


async def test_external_concurrency_limit_and_queue_timeout():
    active = maximum = 0

    async def respond(request):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json={"status": "PROCESSING"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = HttpCheckResultClient(
            http, "https://checks.test", concurrency=2)
        await asyncio.gather(*(client.fetch_result(uuid4()) for _ in range(8)))
        assert maximum == 2
        client.timeout = 0.01
        async with client.semaphore, client.semaphore:
            with pytest.raises(DomainError) as error:
                await client.fetch_result(uuid4())
            assert error.value.status == 504


async def test_invalid_result_is_atomic_and_snapshot_is_immutable(context):
    factory, teacher, student, assignment = context
    submission = await SubmissionsService(factory, student).create(
        {"assignment_id": assignment.id,
            "repository_url": "https://repo.test/source"}, uuid4()
    )
    async with factory() as uow:
        run = (await uow.checks.find())[0]
    service = ChecksService(factory, teacher)
    with pytest.raises(DomainError) as error:
        await service.apply_result(run.id, {"status": "COMPLETED", "result": {}})
    assert error.value.code == "UPSTREAM_INVALID_RESPONSE"
    async with factory() as uow:
        assert (await uow.checks.get(run.id)).status == "PENDING"
    snapshot = {
        "id": uuid4(),
        "submission_id": UUID(submission["id"]),
        "storage_url": "https://storage.test/snapshot",
        "commit_sha": "abc",
        "checksum": "hash",
        "created_at": e.utcnow(),
    }
    data = {"status": "COMPLETED", "result": {}, "snapshot": snapshot}
    await service.apply_result(run.id, data)
    with pytest.raises(DomainError) as error:
        await service.apply_result(
            run.id, {**data, "snapshot": {**snapshot, "commit_sha": "changed"}}
        )
    assert error.value.code == "EVENT_CONFLICT"
