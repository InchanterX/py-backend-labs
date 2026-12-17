import asyncio
import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.entities import utcnow
from src.core.services.outbox import OutboxProcessor
from src.infrastructure.http_policy import HttpPolicy, retry_after_seconds
from src.infrastructure.outbox import HttpEventSender
from src.infrastructure.postgres.database import SqlRepository
from tests import test_workflow as workflow

actors = workflow.actors
setup_course = workflow.setup_course
post = workflow.post
submit = workflow.submit

SECRET = "check-secret-" + "a" * 32
OTHER = "similarity-secret-" + "b" * 32


def signed(client, payload, kind="check", timestamp=None, secret=SECRET):
    body = payload if isinstance(
        payload, bytes) else json.dumps(payload).encode()
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = hmac.new(secret.encode(), stamp.encode() +
                         b"." + body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/webhooks/" + kind + "-events",
        content=body,
        headers={"X-Webhook-Timestamp": stamp,
                 "X-Webhook-Signature": "sha256=" + signature},
    )


@pytest.fixture
def webhook_config(settings):
    settings.webhook_check_secret = SecretStr(SECRET)
    settings.webhook_similarity_secret = SecretStr(OTHER)


def event(client, actors, aid, actor="student"):
    submission = submit(client, actors, aid, actor=actor)
    sid = submission["id"]
    run = client.get(f"/api/v1/submissions/{sid}/checks").json()["data"][0]
    return sid, {
        "event_id": str(uuid4()),
        "run_id": run["id"],
        "occurred_at": utcnow().isoformat(),
        "status": "COMPLETED",
        "result": {"passed": True},
        "snapshot": {
            "id": str(uuid4()),
            "submission_id": sid,
            "storage_url": "https://storage.test/source",
            "commit_sha": "abc",
            "checksum": "sha256:abc",
            "created_at": utcnow().isoformat(),
        },
        "artifacts_url": "https://storage.test/report",
    }


def test_signed_full_cycle(webhook_config, app, app_client, actors, setup_course):
    _, aid = setup_course
    sid, payload = event(app_client, actors, aid)
    commands = []

    async def deliver():
        def handler(request):
            commands.append(json.loads(request.content))
            assert request.headers["Idempotency-Key"]
            return httpx.Response(202)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            processor = OutboxProcessor(
                app.state.uow_factory,
                HttpEventSender(client, "https://checks.test",
                                "https://sim.test"),
            )
            assert await processor.run_once()
            assert not await processor.run_once()

    app_client.portal.call(deliver)
    assert len(commands) == 1
    assert signed(app_client, payload).status_code == 200
    assert signed(app_client, payload).status_code == 200
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "COMPLETED"
    actors("teacher")
    review = post(
        app_client, f"/api/v1/submissions/{sid}/review", {"feedback": "OK", "mark": 90})
    assert review.status_code == 201
    # A late progress event is acknowledged but cannot revert a terminal run.
    late = dict(payload, event_id=str(uuid4()),
                status="PROCESSING", result=None)
    assert signed(app_client, late).status_code == 200
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "COMPLETED"
    conflict = dict(payload, result={"passed": False})
    assert signed(app_client, conflict).status_code == 409
    conflict["event_id"] = str(uuid4())
    assert signed(app_client, conflict).status_code == 409
    assert post(
        app_client, f"/api/v1/submissions/{sid}/checks").status_code == 201
    assert signed(app_client, dict(
        payload, event_id=str(uuid4()))).status_code == 200
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "SUBMITTED"


def test_signature_and_validation(webhook_config, app_client):
    assert app_client.post("/api/v1/webhooks/check-events",
                           json={}).status_code == 401
    assert signed(app_client, {}, timestamp=0).status_code == 401
    assert signed(app_client, {}, secret=OTHER).status_code == 401
    assert signed(app_client, b"{invalid").status_code == 422
    assert signed(app_client, {}).status_code == 422
    assert signed(app_client, b"x" * (1048576 + 1)).status_code == 413
    payload = {
        "event_id": str(uuid4()),
        "run_id": str(uuid4()),
        "occurred_at": utcnow().isoformat(),
        "status": "PROCESSING",
    }
    assert signed(app_client, payload).status_code == 404
    payload["status"] = "COMPLETED"
    assert signed(app_client, payload).status_code == 422


def test_inbox_rollback_and_retry(
    webhook_config, app, app_client, actors, setup_course, monkeypatch
):
    sid, payload = event(app_client, actors, setup_course[1])
    original = SqlRepository.add

    async def fail(self, entity):
        if self.model.__tablename__ == "inbox":
            raise RuntimeError("injected inbox failure")
        return await original(self, entity)

    with monkeypatch.context() as patch:
        patch.setattr(SqlRepository, "add", fail)
        assert signed(app_client, payload).status_code == 500
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "SUBMITTED"
    assert signed(app_client, payload).status_code == 200

    async def inspect():
        async with app.state.uow_factory() as uow:
            assert len(await uow.inbox.find()) == 1
            assert len(await uow.snapshots.find()) == 1

    app_client.portal.call(inspect)


async def test_breaker_recovery_and_bulkhead():
    now = [100.0]
    policy = HttpPolicy(
        concurrency=2, failure_threshold=1, recovery_seconds=10, clock=lambda: now[0]
    )

    async def fail():
        raise DeliveryError(DeliveryFailure.NETWORK_ERROR)

    with pytest.raises(DeliveryError):
        await policy.execute(fail)
    with pytest.raises(DeliveryError) as error:
        await policy.execute(fail)
    assert error.value.failure == DeliveryFailure.CIRCUIT_OPEN
    now[0] += 10
    entered, release = asyncio.Event(), asyncio.Event()

    async def probe():
        entered.set()
        await release.wait()
        return 42

    task = asyncio.create_task(policy.execute(probe))
    await entered.wait()
    with pytest.raises(DeliveryError):
        await policy.execute(fail)
    release.set()
    assert await task == 42
    assert await policy.execute(probe) == 42
    assert policy.failures == 0


@pytest.mark.parametrize("status,retryable", [(400, False), (401, False), (429, True), (503, True)])
async def test_delivery_classification(status, retryable):
    from src.core.entities import OutboxMessage

    message = OutboxMessage(aggregate_id=uuid4(),
                            event_type="CodeCheckRequested", payload={})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                status, headers={"Retry-After": "120"})
        )
    ) as client:
        sender = HttpEventSender(
            client, "https://checks.test", "https://sim.test")
        with pytest.raises(DeliveryError) as error:
            await sender.send(message)
        assert error.value.retryable == retryable
        assert error.value.retry_after == (120 if retryable else None)
    assert retry_after_seconds("invalid") is None
    assert retry_after_seconds("999999999", 60) == 60


def test_similarity_results(webhook_config, app_client, actors, setup_course):
    aid = setup_course[1]
    snapshots = []
    for actor in ["student", "other"]:
        sid, payload = event(app_client, actors, aid, actor=actor)
        assert signed(app_client, payload).status_code == 200
        snapshots.append(payload["snapshot"]["id"])
    actors("teacher")
    run = post(
        app_client, "/api/v1/similarity-runs", {
            "assignment_id": aid, "snapshot_ids": snapshots}
    ).json()
    payload = {
        "event_id": str(uuid4()),
        "run_id": run["id"],
        "occurred_at": utcnow().isoformat(),
        "status": "COMPLETED",
        "result": {"similarity": 0.1},
        "artifacts_url": "https://storage.test/similarity",
    }
    assert signed(app_client, payload, "similarity",
                  secret=SECRET).status_code == 401
    assert signed(app_client, payload, "similarity",
                  secret=OTHER).status_code == 200
    assert signed(app_client, payload, "similarity",
                  secret=OTHER).status_code == 200
    result = app_client.get("/api/v1/similarity-runs/" + run["id"]).json()
    assert result["status"] == "COMPLETED"
    assert result["result"] == {"similarity": 0.1}
    assert app_client.get(
        f"/api/v1/submissions/{sid}/review").json()["data"] == []
    payload["event_id"] = str(uuid4())
    payload["status"] = "FAILED"
    assert signed(app_client, payload, "similarity",
                  secret=OTHER).status_code == 409


def test_concurrent_inbox(webhook_config, app, app_client, actors, setup_course):
    from src.core.schemas.events import CheckEvent
    from src.core.services.inbox import InboxService

    sid, payload = event(app_client, actors, setup_course[1])
    parsed = CheckEvent.model_validate(payload)
    data = parsed.model_dump(exclude={"event_id", "run_id", "occurred_at"})
    data["snapshot"]["storage_url"] = str(data["snapshot"]["storage_url"])
    data["artifacts_url"] = str(data["artifacts_url"])

    async def concurrent():
        service = InboxService(app.state.uow_factory)
        await asyncio.gather(
            *(
                service.handle("check", parsed.event_id,
                               parsed.run_id, data, "a" * 64)
                for _ in range(6)
            )
        )
        async with app.state.uow_factory() as uow:
            assert len(await uow.inbox.find()) == 1
            assert len(await uow.snapshots.find()) == 1

    app_client.portal.call(concurrent)
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "COMPLETED"


async def test_bulkhead_limits_and_cancelled_probe():
    policy = HttpPolicy(concurrency=2, failure_threshold=1,
                        recovery_seconds=1, clock=lambda: 10)
    entered = 0
    peak = 0
    release = asyncio.Event()

    async def work():
        nonlocal entered, peak
        entered += 1
        peak = max(peak, entered)
        await release.wait()
        entered -= 1

    tasks = [asyncio.create_task(policy.execute(work)) for _ in range(5)]
    for _ in range(20):
        await asyncio.sleep(0)
    assert peak == 2
    release.set()
    await asyncio.gather(*tasks)
    policy.open_until = 9
    release.clear()
    task = asyncio.create_task(policy.execute(work))
    for _ in range(10):
        await asyncio.sleep(0)
    assert policy.probing
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not policy.probing
    release.set()
    await policy.execute(work)


async def test_stopped_outbox_and_retry_after(database):
    from tests.test_outbox import Clock, Sender, enqueue, read

    clock, sender = Clock(), Sender()
    processor = OutboxProcessor(
        database, sender, clock=clock, jitter=lambda low, high: high)
    message = await enqueue(database, clock)
    sender.failure = DeliveryError(
        DeliveryFailure.HTTP_ERROR, 429, retry_after=120)
    assert await processor.run_once()
    row = await read(database, message.id)
    assert (row.next_attempt_at - clock()).total_seconds() == 120
    clock.advance(120)
    sender.failure = DeliveryError(
        DeliveryFailure.HTTP_ERROR, 400, retryable=False)
    assert await processor.run_once()
    assert (await read(database, message.id)).stopped_at == clock()
    clock.advance(10000)
    assert not await processor.run_once()
