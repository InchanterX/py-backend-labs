import asyncio
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from celery.beat import Scheduler
from celery.contrib.testing.worker import start_worker
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import event

from src.core.entities import utcnow
from src.core.identity import CurrentUser, Role
from src.infrastructure.celery_app import create_celery_app
from src.web.app import create_app
from src.web.dependencies import get_current_user
from src.web.lifespans import lifespan_app
from src.web.routers import ROUTERS
from tests.test_outbox import enqueue, read
from tests.test_workflow import post


@pytest.fixture
def redis_settings(settings):
    url = os.getenv("TEST_REDIS_URL")
    if not url:
        pytest.skip("Set TEST_REDIS_URL to run tests with Redis")
    prefix = f"course-service:test:{uuid4().hex}"
    with Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as redis:
        assert redis.ping()
        try:
            yield settings.model_copy(
                update={
                    "redis_url": SecretStr(url),
                    "redis_key_prefix": prefix,
                    "redis_timeout_seconds": 2,
                }
            )
        finally:
            keys = list(redis.scan_iter(match=f"{prefix}:*"))
            if keys:
                redis.delete(*keys)


def build_app(settings, **flags):
    return create_app(settings.model_copy(update=flags), ROUTERS, lifespan=lifespan_app)


def act_as(app, user):
    app.dependency_overrides[get_current_user] = lambda: user


def track_course_queries(app):
    queries = []

    def count_select(_connection, _cursor, statement, *_args):
        if statement.startswith("SELECT") and (
            "FROM courses" in statement or "FROM course_list_revision" in statement
        ):
            queries.append(statement)

    event.listen(app.state.database.engine.sync_engine,
                 "before_cursor_execute", count_select)
    return queries


def test_cache_comparison_and_invalidation(redis_settings):
    admin = CurrentUser(uuid4(), frozenset({Role.ADMIN}))
    student = CurrentUser(uuid4(), frozenset({Role.STUDENT}))
    courses = "/api/v1/courses"
    uncached = build_app(redis_settings)
    cached = build_app(redis_settings, cache_enabled=True)
    act_as(uncached, admin)
    act_as(cached, admin)
    with TestClient(uncached) as raw, TestClient(cached) as api:
        created = post(
            raw, courses, {"teacher_id": str(
                admin.user_id), "title": "Python Backend Course"}
        )
        assert created.status_code == 201
        detail = f"{courses}/{created.json()['id']}"
        uncached_queries = track_course_queries(uncached)
        cached_queries = track_course_queries(cached)
        assert raw.get(courses).status_code == 200
        expected = raw.get(courses).json()
        assert len(uncached_queries) == 4  # Two COUNT + page queries.
        assert api.get(courses).json() == expected
        assert len(cached_queries) == 3  # Revision + COUNT + page.
        assert api.get(courses).json() == expected
        assert len(cached_queries) == 4  # A hit only reads the revision.
        with Redis.from_url(redis_settings.redis_url.get_secret_value()) as redis:
            keys = list(redis.scan_iter(
                f"{redis_settings.redis_key_prefix}:courses:*"))
            assert len(keys) == 1
            assert 0 < redis.ttl(keys[0]) <= redis_settings.cache_ttl_seconds

        assert raw.patch(detail, json={"status": "ACTIVE"}).status_code == 200
        assert api.get(courses).json()["data"][0]["status"] == "ACTIVE"
        act_as(cached, student)
        assert api.get(courses).json()["data"] == []
        assert (
            post(raw, f"{detail}/students",
                 {"student_id": str(student.user_id)}).status_code == 201
        )
        assert len(api.get(courses).json()["data"]) == 1
        assert api.get(courses, params={"status": "DRAFT"}).json()[
            "data"] == []
        assert raw.delete(
            f"{detail}/students/{student.user_id}").status_code == 204
        assert api.get(courses).json()["data"] == []
        assert raw.delete(detail).status_code == 204
        act_as(cached, admin)
        assert api.get(courses).json()["data"] == []


def test_redis_rate_limit_is_shared_between_api_instances(redis_settings):
    configs = {"rate_limit_enabled": True,
               "rate_limit_requests": 2, "rate_limit_window_seconds": 5}
    first, second = build_app(
        redis_settings, **configs), build_app(redis_settings, **configs)
    user = CurrentUser(uuid4(), frozenset({Role.STUDENT}))
    act_as(first, user)
    act_as(second, user)
    with TestClient(first) as one, TestClient(second) as two:
        path = "/api/v1/courses"
        assert one.get(path).status_code == 200
        assert two.get(path).status_code == 200
        response = two.get(path)
        assert response.status_code == 429
        assert 1 <= int(response.headers["Retry-After"]) <= 5
        assert response.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert two.get("/api/v1/health").status_code == 200
        act_as(second, CurrentUser(uuid4(), user.roles))
        assert two.get(path).status_code == 200


def test_redis_outage_uses_postgres_without_rate_limit(settings):
    with socket.socket() as offline:
        offline.bind(("127.0.0.1", 0))
        url = SecretStr(f"redis://127.0.0.1:{offline.getsockname()[1]}/1")
        app = build_app(
            settings,
            redis_url=url,
            cache_enabled=True,
            rate_limit_enabled=True,
            rate_limit_requests=1,
        )
        with TestClient(app) as client:
            assert client.get("/api/v1/courses").status_code == 200
            assert client.get("/api/v1/courses").status_code == 200


def test_celery_dispatches_through_redis(redis_settings, database):
    seen_keys = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            seen_keys.append(self.headers["Idempotency-Key"])
            self.send_response(503 if len(seen_keys) == 1 else 202)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            upstream = f"http://127.0.0.1:{server.server_port}"
            config = redis_settings.model_copy(
                update={
                    "outbox_enabled": True,
                    "outbox_mode": "celery",
                    "celery_broker_url": redis_settings.redis_url,
                    "checks_base_url": upstream,
                    "similarity_base_url": upstream,
                    "outbox_retry_base_seconds": 0.05,
                }
            )
            queued = asyncio.run(enqueue(database, utcnow))
            celery = create_celery_app(config)
            scheduler = Scheduler(app=celery)
            entry = scheduler.schedule["process-outbox"]
            with (
                start_worker(celery, pool="solo", perform_ping_check=False),
                celery.connection_for_write() as connection,
            ):
                producer = celery.amqp.Producer(connection)
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    scheduler.apply_async(
                        entry, producer=producer, advance=False)
                    stored = asyncio.run(read(database, queued.id))
                    if stored.published_at:
                        break
                    sleep(0.1)
                assert stored.published_at is not None
                assert stored.attempts == 2 and stored.stopped_at is None
                assert seen_keys == [str(queued.id), str(queued.id)]
        finally:
            server.shutdown()
            thread.join(timeout=2)
