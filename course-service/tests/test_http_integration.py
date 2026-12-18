"""Exercise real sockets and HTTP framing, without a database or MockTransport."""

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from src.core.delivery import DeliveryError, DeliveryFailure
from src.core.entities import OutboxMessage
from src.core.errors import DomainError
from src.infrastructure.checks import HttpCheckResultClient
from src.infrastructure.outbox import HttpEventSender


@pytest.fixture
def upstream():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tests.unstable_service:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "critical",
            "--no-access-log",
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        with httpx.Client(timeout=0.2, trust_env=False) as client:
            while True:
                if process.poll() is not None:
                    pytest.fail("Unstable upstream exited before startup")
                try:
                    if client.get(url + "/ok/").status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                if time.monotonic() > deadline:
                    pytest.fail("Unstable upstream startup timed out")
                time.sleep(0.02)
        yield url, process
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


async def test_real_total_timeout_opens_breaker(upstream):
    url, _ = upstream
    async with httpx.AsyncClient(trust_env=False) as client:
        sender = HttpEventSender(
            client, url + "/delay", url, timeout_seconds=0.06, failure_threshold=1
        )
        # Per-phase timeouts exceed the total deadline: exercise the policy timer.
        sender.timeout = httpx.Timeout(2)
        message = OutboxMessage(aggregate_id=uuid4(), event_type="CodeCheckRequested", payload={})
        with pytest.raises(DeliveryError) as first:
            await sender.send(message)
        assert first.value.failure == DeliveryFailure.TIMEOUT
        with pytest.raises(DeliveryError) as second:
            await sender.send(message)
        assert second.value.failure == DeliveryFailure.CIRCUIT_OPEN
        assert sender.policies[message.event_type].failures == 1


@pytest.mark.parametrize("scenario", ["broken_content", "broken_stream", "shutdown"])
async def test_real_protocol_and_disconnect_failures(upstream, scenario):
    url, process = upstream
    async with httpx.AsyncClient(trust_env=False) as client:
        sender = HttpEventSender(client, url + "/" + scenario, url, timeout_seconds=2)
        message = OutboxMessage(aggregate_id=uuid4(), event_type="CodeCheckRequested", payload={})
        with pytest.raises(DeliveryError) as error:
            await sender.send(message)
        assert error.value.failure == DeliveryFailure.NETWORK_ERROR
        assert error.value.retryable
        if scenario == "shutdown":
            await asyncio.to_thread(process.wait, 3)
            with pytest.raises(DeliveryError) as retry:
                await sender.send(message)
            assert retry.value.failure in {DeliveryFailure.NETWORK_ERROR, DeliveryFailure.TIMEOUT}


async def test_real_result_client_timeout_and_success(upstream):
    url, _ = upstream
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = HttpCheckResultClient(client, url + "/ok")
        assert (await adapter.fetch_result(uuid4()))["status"] == "PROCESSING"
        adapter = HttpCheckResultClient(client, url + "/delay", timeout=0.05, failure_threshold=1)
        with pytest.raises(DomainError) as first:
            await adapter.fetch_result(uuid4())
        assert first.value.status == 504
        with pytest.raises(DomainError) as second:
            await adapter.fetch_result(uuid4())
        assert second.value.status == 503
        assert adapter.policy.failures == 1


async def test_queue_timeout_is_not_receiver_failure():
    from src.infrastructure.http_policy import HttpPolicy

    policy = HttpPolicy(concurrency=1, failure_threshold=1)
    await policy.semaphore.acquire()

    async def unused():
        pytest.fail("No receiver call while bulkhead is full")

    try:
        with pytest.raises(TimeoutError):
            await policy.execute(unused, timeout=0.01)
        assert policy.failures == 0
        assert policy.open_until == 0
    finally:
        policy.semaphore.release()


async def test_outbox_allows_adapter_to_record_its_timeout(database, upstream):
    from src.core.services.outbox import OutboxProcessor

    url, _ = upstream
    message = OutboxMessage(aggregate_id=uuid4(), event_type="CodeCheckRequested", payload={})
    async with database() as uow:
        await uow.outbox.add(message)
        await uow.commit()
    async with httpx.AsyncClient(trust_env=False) as client:
        sender = HttpEventSender(
            client, url + "/delay", url, timeout_seconds=0.06, failure_threshold=1
        )
        sender.timeout = httpx.Timeout(2)
        processor = OutboxProcessor(database, sender, send_timeout_seconds=0.06)
        assert await processor.run_once()
        assert sender.policies[message.event_type].failures == 1
    async with database() as uow:
        row = await uow.outbox.get(message.id)
        assert row.last_error == "TIMEOUT"
        assert row.stopped_at is None
        assert row.published_at is None


async def test_real_http_status_is_retryable(upstream):
    url, _ = upstream
    async with httpx.AsyncClient(trust_env=False) as client:
        sender = HttpEventSender(client, url, url)
        sender.routes["CodeCheckRequested"] = url + "/ok/checks?status_code=503"
        message = OutboxMessage(aggregate_id=uuid4(), event_type="CodeCheckRequested", payload={})
        with pytest.raises(DeliveryError) as error:
            await sender.send(message)
        assert error.value.code == "HTTP_ERROR_503"
        assert error.value.retryable
