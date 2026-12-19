import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from src.core.config import AuthSettings, Settings
from src.core.entities import OutboxMessage
from src.core.services.outbox import OutboxProcessor
from src.infrastructure.outbox import HttpEventSender
from src.infrastructure.outbox_worker import OutboxRunner
from src.infrastructure.postgres.database import SqlUnitOfWork


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 17, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class Sender:
    def __init__(self):
        self.messages = []
        self.failure = None

    async def send(self, message):
        self.messages.append(message)
        if self.failure:
            raise self.failure


@pytest.fixture
def context(database):
    clock = Clock()
    sender = Sender()

    factory = database

    processor = OutboxProcessor(
        factory, sender, clock=clock, jitter=lambda low, high: high)
    return factory, clock, sender, processor


async def enqueue(factory, clock, event_type="CodeCheckRequested", **kwargs):
    row = OutboxMessage(
        aggregate_id=uuid4(),
        event_type=event_type,
        payload={},
        created_at=clock(),
        updated_at=clock(),
        next_attempt_at=clock(),
        **kwargs,
    )
    row.payload = {
        "event_id": str(row.id),
        "event_type": event_type,
        "schema_version": 1,
        "occurred_at": clock().isoformat(),
        "request_id": str(uuid4()),
        "aggregate_id": str(row.aggregate_id),
        "payload": {"run_id": str(uuid4())},
    }
    async with factory() as uow:
        await uow.outbox.add(row)
        await uow.commit()
    return row


async def read(factory, event_id):
    async with factory() as uow:
        return await uow.outbox.get(event_id)


async def test_commit_boundary_and_success(context):
    factory, clock, sender, processor = context
    async with factory() as uow:
        await uow.outbox.add(
            OutboxMessage(
                aggregate_id=uuid4(),
                event_type="CodeCheckRequested",
                payload={},
                next_attempt_at=clock(),
            )
        )
        # No commit: never becomes eligible for dispatch.
    assert not await processor.run_once()
    event = await enqueue(factory, clock)
    assert await processor.run_once()
    stored = await read(factory, event.id)
    assert stored.published_at == clock()
    assert stored.lease_token is stored.lease_until is stored.last_error is None
    assert stored.attempts == 1
    assert not await processor.run_once()
    assert sender.messages[0].payload == event.payload


async def test_retry_schedule_caps_and_error_sanitization(context, caplog):
    factory, clock, sender, processor = context
    processor.max_attempts = 8
    event = await enqueue(factory, clock)
    sender.failure = RuntimeError("secret token at https://user:password@test")
    for delay in [2, 4, 8, 16, 32, 60, 60]:
        assert await processor.run_once()
        stored = await read(factory, event.id)
        assert stored.published_at is None
        assert stored.last_error == "SEND_FAILED"
        assert stored.next_attempt_at == clock() + timedelta(seconds=delay)
        assert stored.lease_token is stored.lease_until is None
        assert not await processor.run_once()
        clock.advance(delay)
    assert "secret" not in caplog.text and "password" not in caplog.text
    assert processor.retry_delay(10**100) == 60
    processor.jitter = lambda low, high: low
    assert processor.retry_delay(1) == 1.6
    sender.failure = None
    assert await processor.run_once()
    assert (await read(factory, event.id)).last_error is None


@pytest.mark.parametrize("interrupted", [False, True])
async def test_delivery_attempt_limit(context, interrupted):
    factory, clock, sender, processor = context
    processor.max_attempts = 2
    sender.failure = RuntimeError("temporary")
    event = await enqueue(factory, clock)
    assert await processor.run_once()
    clock.advance(2)
    if interrupted:
        claimed = await processor.claim()
        assert claimed is not None and claimed.attempts == 2
        clock.advance(processor.lease_seconds)
    assert await processor.run_once()
    stored = await read(factory, event.id)
    assert stored.attempts == 2 and stored.stopped_at == clock()
    assert stored.lease_until is stored.lease_token is stored.published_at is None
    assert stored.last_error == (
        "ATTEMPTS_EXHAUSTED" if interrupted else "SEND_FAILED")
    assert len(sender.messages) == (1 if interrupted else 2)
    clock.advance(120)
    assert not await processor.run_once()


async def test_competing_processors_and_io_outside_uow(context):
    factory, clock, _, processor = context
    event = await enqueue(factory, clock)
    sending = asyncio.Event()
    finish = asyncio.Event()

    class BlockingSender:
        async def send(self, message):
            async with asyncio.timeout(1), factory() as uow:
                assert (await uow.outbox.get(event.id)).lease_token == message.lease_token
            sending.set()
            await finish.wait()

    processor.sender = BlockingSender()
    first = asyncio.create_task(processor.run_once())
    await asyncio.wait_for(sending.wait(), 1)
    other = OutboxProcessor(factory, Sender(), clock=clock)
    assert not await other.run_once()
    finish.set()
    assert await first
    assert (await read(factory, event.id)).published_at is not None


async def test_expired_lease_fences_old_owner(context):
    factory, clock, _, processor = context
    event = await enqueue(factory, clock)
    first = await processor.claim()
    assert first is not None
    assert not await processor.claim()
    clock.advance(30)
    # Even without a new owner an expired token cannot acknowledge.
    assert not await processor.settle(event.id, first.lease_token, None)
    second = await processor.claim()
    assert second.lease_token != first.lease_token
    assert second.attempts == 2
    for error in [None, "TIMEOUT"]:
        assert not await processor.settle(event.id, first.lease_token, error)
    assert await processor.settle(event.id, second.lease_token, None)
    assert not await processor.settle(event.id, second.lease_token, "TIMEOUT")
    assert not await processor.settle(uuid4(), second.lease_token, None)


async def test_ack_commit_failure_redelivers_same_event(context, monkeypatch):
    factory, clock, sender, processor = context
    event = await enqueue(factory, clock)
    original_commit = SqlUnitOfWork.commit
    fail = False
    effects = set()

    class Receiver:
        async def send(self, message):
            nonlocal fail
            sender.messages.append(message)
            effects.add(message.id)  # Simulated receiver deduplication.
            if len(sender.messages) == 1:
                fail = True

    async def commit(uow):
        nonlocal fail
        if fail:
            fail = False
            raise RuntimeError("ack write failure")
        await original_commit(uow)

    monkeypatch.setattr(SqlUnitOfWork, "commit", commit)
    processor.sender = Receiver()
    with pytest.raises(RuntimeError, match="ack write failure"):
        await processor.run_once()
    row = await read(factory, event.id)
    assert row.published_at is None and row.lease_until is not None
    # Restart processor, retaining the same store; expiry makes the event due again.
    clock.advance(30)
    restarted = OutboxProcessor(factory, processor.sender, clock=clock)
    assert await restarted.run_once()
    assert [m.id for m in sender.messages] == [event.id, event.id]
    assert sender.messages[0].payload == sender.messages[1].payload
    assert len(effects) == 1
    assert (await read(factory, event.id)).published_at is not None


async def test_interrupted_send_is_recoverable(context):
    factory, clock, sender, processor = context
    event = await enqueue(factory, clock)
    started = asyncio.Event()

    class InterruptedSender:
        async def send(self, message):
            started.set()
            await asyncio.Event().wait()

    processor.sender = InterruptedSender()
    task = asyncio.create_task(processor.run_once())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await read(factory, event.id)).published_at is None
    clock.advance(30)
    processor.sender = sender
    assert await processor.run_once()


async def test_processor_bounds_send_duration(context):
    factory, clock, _, processor = context
    event = await enqueue(factory, clock)
    processor.send_timeout_seconds = 0.01

    class SlowSender:
        async def send(self, message):
            await asyncio.Event().wait()

    processor.sender = SlowSender()
    assert await processor.run_once()
    assert (await read(factory, event.id)).last_error == "TIMEOUT"


@pytest.mark.parametrize(
    "event_type,path",
    [("CodeCheckRequested", "/api/checks"),
     ("SimilarityCheckRequested", "/api/similarity-runs")],
)
async def test_http_routing_envelope_headers_and_2xx(context, event_type, path):
    factory, clock, _, _ = context
    event = await enqueue(factory, clock, event_type)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(202, json={"accepted": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        adapter = HttpEventSender(
            http, "https://checks.test/api/", "https://similarity.test/api/")
        await adapter.send(event)
        await adapter.send(event)
    assert len(requests) == 2
    for request in requests:
        assert request.url.path == path
        assert request.url.host == (
            "checks.test" if event_type == "CodeCheckRequested" else "similarity.test"
        )
        assert request.headers["Idempotency-Key"] == str(event.id)
        assert request.headers["X-Request-ID"] == event.payload["request_id"]
        assert json.loads(request.content) == event.payload


@pytest.mark.parametrize(
    "mode,code",
    [
        ("timeout", "TIMEOUT"),
        ("network", "NETWORK_ERROR"),
        ("503", "HTTP_ERROR_503"),
        ("400", "HTTP_ERROR_400"),
        ("302", "HTTP_ERROR_302"),
        ("unknown", "UNSUPPORTED_EVENT"),
    ],
)
async def test_http_failures_persist_only_safe_code(context, mode, code):
    factory, clock, _, processor = context
    event = await enqueue(factory, clock, "unknown" if mode == "unknown" else "CodeCheckRequested")

    def respond(request):
        if mode == "timeout":
            raise httpx.ReadTimeout("secret", request=request)
        if mode == "network":
            raise httpx.ConnectError("secret", request=request)
        return httpx.Response(int(mode), text="secret", headers={"Location": "https://other.test"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        processor.sender = HttpEventSender(
            http, "https://checks.test", "https://similarity.test")
        assert await processor.run_once()
    stored = await read(factory, event.id)
    assert stored.last_error == code
    assert stored.published_at is None


async def test_runner_stops_between_events_and_finishes_current(context):
    factory, clock, _, processor = context
    first = await enqueue(factory, clock)
    second = await enqueue(factory, clock)
    sending = asyncio.Event()
    finish = asyncio.Event()

    class BlockingSender:
        async def send(self, message):
            sending.set()
            await finish.wait()

    processor.sender = BlockingSender()
    runner = OutboxRunner(processor, shutdown_timeout_seconds=1)
    runner.start()
    with pytest.raises(RuntimeError):
        runner.start()
    await asyncio.wait_for(sending.wait(), 1)
    stop = asyncio.create_task(runner.stop())
    await asyncio.sleep(0)
    finish.set()
    await asyncio.wait_for(stop, 1)
    rows = [await read(factory, event.id) for event in [first, second]]
    assert sum(row.published_at is not None for row in rows) == 1
    assert sum(row.attempts for row in rows) == 1
    assert runner.task.done()


async def test_runner_forces_cancellation_and_wakes_from_idle(context):
    factory, clock, _, processor = context
    event = await enqueue(factory, clock)
    started = asyncio.Event()

    class SlowSender:
        async def send(self, message):
            started.set()
            await asyncio.Event().wait()

    processor.sender = SlowSender()
    runner = OutboxRunner(processor, shutdown_timeout_seconds=0.01)
    runner.start()
    await asyncio.wait_for(started.wait(), 1)
    await runner.stop()
    assert runner.task.cancelled()
    assert (await read(factory, event.id)).published_at is None
    # The pending lease makes the next runner idle; stopping must wake its poll wait.
    idle = OutboxRunner(processor, poll_interval_seconds=1000)
    await idle.stop()  # Safe before start.
    idle.start()
    await asyncio.sleep(0)
    await asyncio.wait_for(idle.stop(), 1)
    assert idle.task.done()


async def test_runner_continues_after_storage_failure(context, monkeypatch):
    _, _, _, processor = context
    reached = asyncio.Event()
    calls = 0

    async def once():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("storage unavailable")
        reached.set()
        return False

    monkeypatch.setattr(processor, "run_once", once)
    runner = OutboxRunner(processor, poll_interval_seconds=0.001)
    runner.start()
    await asyncio.wait_for(reached.wait(), 1)
    await runner.stop()
    assert calls >= 2


@pytest.mark.parametrize(
    "changes",
    [
        {"outbox_enabled": True},
        {"outbox_retry_base_seconds": 100},
        {"outbox_poll_interval_seconds": 0},
        {"outbox_lease_seconds": 10},
        {"outbox_send_timeout_seconds": float("inf")},
    ],
)
def test_configuration_rejects_invalid_outbox(changes):
    with pytest.raises(ValidationError):
        Settings(auth=AuthSettings(provider="mock", _env_file=None),
                 _env_file=None, **changes)


def test_lifespan_starts_and_stops_runner(settings):
    from fastapi.testclient import TestClient

    from src.web.app import create_app
    from src.web.lifespans import lifespan_app
    from src.web.routers import ROUTERS

    settings = Settings(
        database_url=settings.database_url,
        database_schema=settings.database_schema,
        auth=settings.auth,
        outbox_enabled=True,
        checks_base_url="https://checks.test",
        similarity_base_url="https://similarity.test",
        _env_file=None,
    )
    app = create_app(settings, ROUTERS, lifespan=lifespan_app)
    with TestClient(app) as client:
        runner = app.state.outbox_runner
        assert runner.task is not None and not runner.task.done()
        assert client.get("/api/v1/health").status_code == 200
    assert runner.task.done()
    assert runner.processor.sender.client.is_closed


def test_env_configuration(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "AUTH_PROVIDER=mock\nOUTBOX_ENABLED=true\n"
        "CHECKS_BASE_URL=http://localhost:9000\nSIMILARITY_BASE_URL=http://localhost:9001\n"
        "OUTBOX_POLL_INTERVAL_SECONDS=0.25\n",
        encoding="utf-8",
    )
    config = Settings()
    assert config.outbox_enabled
    assert config.outbox_poll_interval_seconds == 0.25


def test_http_submission_is_dispatched_automatically(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from src.core.entities import utcnow
    from src.core.identity import CurrentUser, Role
    from src.web.app import create_app
    from src.web.dependencies import get_current_user
    from src.web.lifespans import lifespan_app
    from src.web.routers import ROUTERS

    received = []
    delivered = asyncio.Event()
    real_client = httpx.AsyncClient

    async def receive(request):
        received.append(request)
        delivered.set()
        return httpx.Response(202)

    def http_client(**kwargs):
        return real_client(transport=httpx.MockTransport(receive), **kwargs)

    monkeypatch.setattr("src.web.lifespans.httpx.AsyncClient", http_client)
    config = Settings(
        database_url=settings.database_url,
        database_schema=settings.database_schema,
        auth=settings.auth,
        outbox_enabled=True,
        checks_base_url="https://checks.test",
        similarity_base_url="https://similarity.test",
        outbox_poll_interval_seconds=0.001,
        _env_file=None,
    )
    app = create_app(config, ROUTERS, lifespan=lifespan_app)
    user = CurrentUser(uuid4(), frozenset({Role.ADMIN, Role.STUDENT}))
    app.dependency_overrides[get_current_user] = lambda: user

    async def wait_for_publication():
        await asyncio.wait_for(delivered.wait(), 1)
        async with asyncio.timeout(1):
            while True:
                async with app.state.uow_factory() as uow:
                    rows = await uow.outbox.find()
                    if rows and rows[0].published_at is not None:
                        return rows[0]
                await asyncio.sleep(0)

    with TestClient(app) as client:

        def post(path, body):
            response = client.post(path, json=body, headers={
                                   "Idempotency-Key": str(uuid4())})
            assert response.status_code == 201, response.json()
            return response.json()

        course = post(
            "/api/v1/courses", {"title": "Python backend course",
                                "teacher_id": str(user.user_id)}
        )
        post(f"/api/v1/courses/{course['id']}/students",
             {"student_id": str(user.user_id)})
        today = str(utcnow().date())
        assignment = post(
            "/api/v1/assignments",
            {
                "course_id": course["id"],
                "title": "Lab",
                "submit_limit": 3,
                "date_start": today,
                "date_end": today,
            },
        )
        assert (
            client.patch(
                f"/api/v1/courses/{course['id']}", json={"status": "ACTIVE"}).status_code
            == 200
        )
        submission = post(
            "/api/v1/submissions",
            {"assignment_id": assignment["id"],
                "repository_url": "https://repo.test/source"},
        )
        event = client.portal.call(wait_for_publication)
        assert len(received) == 1
        assert received[0].url == "https://checks.test/checks"
        assert received[0].headers["Idempotency-Key"] == str(event.id)
        assert json.loads(received[0].content)[
            "payload"]["submission_id"] == submission["id"]
        # Acceptance is not a completed code check.
        assert client.get(
            f"/api/v1/submissions/{submission['id']}").json()["status"] == "SUBMITTED"
