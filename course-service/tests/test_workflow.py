from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from src.core.entities import utcnow
from src.core.identity import CurrentUser, Role
from src.core.services.checks import ChecksService
from src.web.dependencies import get_current_user


@pytest.fixture
def actors(app):
    users = {
        name: CurrentUser(uuid4(), frozenset({role}))
        for name, role in [
            ("admin", Role.ADMIN),
            ("teacher", Role.PROFESSOR),
            ("other_teacher", Role.PROFESSOR),
            ("student", Role.STUDENT),
            ("other", Role.STUDENT),
        ]
    }

    def act(name):
        app.dependency_overrides[get_current_user] = lambda: users[name]
        return users[name]

    act.users = users
    return act


def post(client, path, body=None, key=None):
    return client.post(path, json=body, headers={"Idempotency-Key": str(key or uuid4())})


@pytest.fixture
def setup_course(app_client, actors):
    actors("admin")
    course = post(
        app_client,
        "/api/v1/courses",
        {"title": "Python backend course", "teacher_id": str(
            actors.users["teacher"].user_id)},
    ).json()
    assert "id" in course, course
    cid = course["id"]
    actors("teacher")
    for name in ["student", "other"]:
        assert (
            post(
                app_client,
                f"/api/v1/courses/{cid}/students",
                {"student_id": str(actors.users[name].user_id)},
            ).status_code
            == 201
        )
    today = datetime.now(UTC).date()
    assignment = post(
        app_client,
        "/api/v1/assignments",
        {
            "course_id": cid,
            "title": "Lab 1",
            "submit_limit": 3,
            "date_start": str(today - timedelta(days=1)),
            "date_end": str(today + timedelta(days=1)),
        },
    ).json()
    assert "id" in assignment, assignment
    assert app_client.patch(
        f"/api/v1/courses/{cid}", json={"status": "ACTIVE"}).status_code == 200
    return cid, assignment["id"]


def submit(client, actors, aid, actor="student", key=None):
    actors(actor)
    response = post(
        client,
        "/api/v1/submissions",
        {"assignment_id": aid, "repository_url": "https://github.com/student/lab"},
        key,
    )
    assert response.status_code == 201, response.json()
    return response.json()


def complete(app, client, actors, sid):
    actors("teacher")
    run = client.get(f"/api/v1/submissions/{sid}/checks").json()["data"][0]
    snapshot = {
        "id": uuid4(),
        "submission_id": UUID(sid),
        "storage_url": "https://storage.test/source",
        "commit_sha": "abc123",
        "checksum": "sha256:test",
        "created_at": utcnow(),
    }
    service = ChecksService(app.state.uow_factory, actors.users["teacher"])
    data = {
        "status": "COMPLETED",
        "result": {"passed": False},
        "snapshot": snapshot,
        "artifacts_url": "https://storage.test/report",
    }
    client.portal.call(service.apply_result, UUID(run["id"]), data)
    return run, snapshot, service, data


def test_full_workflow(app, app_client, actors, setup_course):
    cid, aid = setup_course
    first = submit(app_client, actors, aid)
    assert first["student_id"] == str(actors.users["student"].user_id)
    assert first["attempt_no"] == 1
    assert "review_id" not in first
    sid = first["id"]
    assert app_client.get(
        f"/api/v1/submissions/{sid}/artifacts").json()["data"] == []
    assert app_client.get(
        f"/api/v1/submissions/{sid}/snapshot").status_code == 404
    actors("teacher")
    assert post(
        app_client, f"/api/v1/submissions/{sid}/checks").status_code == 409
    assert (
        post(
            app_client, f"/api/v1/submissions/{sid}/review", {
                "feedback": "ok", "mark": 80}
        ).status_code
        == 409
    )
    run, snapshot, service, data = complete(app, app_client, actors, sid)
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "COMPLETED"
    assert app_client.get(
        f"/api/v1/submissions/{sid}/snapshot").json()["id"] == str(snapshot["id"])
    assert len(app_client.get(
        f"/api/v1/submissions/{sid}/artifacts").json()["data"]) == 1
    review = post(
        app_client, f"/api/v1/submissions/{sid}/review", {
            "feedback": "ok", "mark": 80}
    ).json()
    rid = review["id"]
    assert app_client.get(
        f"/api/v1/submissions/{sid}/review/{rid}").status_code == 200
    assert (
        app_client.patch(
            f"/api/v1/submissions/{sid}/review/{rid}", json={"mark": 90}).status_code
        == 200
    )
    newer = post(
        app_client, f"/api/v1/submissions/{sid}/review", {
            "feedback": "revised", "mark": 95}
    ).json()
    assert (
        app_client.patch(
            f"/api/v1/submissions/{sid}/review/{rid}", json={"mark": 85}).status_code
        == 409
    )
    key = uuid4()
    retry = post(app_client, f"/api/v1/submissions/{sid}/checks", key=key)
    assert retry.status_code == 201
    assert retry.json()["snapshot_id"] == str(snapshot["id"])
    assert post(
        app_client, f"/api/v1/submissions/{sid}/checks", key=key).json() == retry.json()
    assert newer["id"] != rid
    # Old results must not change the new pending run's submission status.
    app_client.portal.call(service.apply_result, UUID(run["id"]), data)
    assert app_client.get(
        f"/api/v1/submissions/{sid}").json()["status"] == "SUBMITTED"
    actors("student")
    assert len(app_client.get(
        f"/api/v1/submissions/{sid}/review").json()["data"]) == 2
    assert (
        post(
            app_client, f"/api/v1/submissions/{sid}/review", {
                "feedback": "fake", "mark": 100}
        ).status_code
        == 403
    )
    assert app_client.delete(f"/api/v1/submissions/{sid}").status_code == 405
    assert (
        app_client.patch(
            f"/api/v1/submissions/{sid}", json={"repository_url": "https://x.test"}
        ).status_code
        == 405
    )


def test_access_and_lists(app_client, actors, setup_course):
    cid, aid = setup_course
    first = submit(app_client, actors, aid)
    second = submit(app_client, actors, aid, "other")
    actors("student")
    assert app_client.get(
        f"/api/v1/submissions/{second['id']}").status_code == 403
    rows = app_client.get(
        "/api/v1/submissions?limit=1&sort=submitted_at:desc").json()
    assert rows["pagination"]["total"] == 1
    assert rows["data"][0]["id"] == first["id"]
    assert (
        app_client.get("/api/v1/submissions", params={"student_id": second["student_id"]}).json()[
            "data"
        ]
        == []
    )
    assert app_client.get(f"/api/v1/courses/{cid}/students").status_code == 403
    actors("other_teacher")
    assert app_client.get(f"/api/v1/courses/{cid}").status_code == 403
    assert app_client.get("/api/v1/courses").json()["pagination"]["total"] == 0
    assert app_client.get("/api/v1/assignments").json()["data"] == []
    actors("teacher")
    assert app_client.get(f"/api/v1/assignments/{aid}").status_code == 200
    assert len(app_client.get(
        f"/api/v1/courses/{cid}/students").json()["data"]) == 2
    assert len(app_client.get("/api/v1/submissions").json()["data"]) == 2
    assert (
        app_client.patch(
            f"/api/v1/courses/{cid}", json={"teacher_id": str(uuid4())}).status_code
        == 403
    )
    assert (
        app_client.delete(
            f"/api/v1/courses/{cid}/students/{first['student_id']}").status_code
        == 204
    )
    actors("student")
    assert app_client.get(
        f"/api/v1/submissions/{first['id']}").status_code == 403
    assert app_client.get("/api/v1/submissions").json()["data"] == []


def test_idempotency_state_and_limits(app_client, actors, setup_course):
    cid, aid = setup_course
    key = uuid4()
    first = submit(app_client, actors, aid, key=key)
    assert submit(app_client, actors, aid, key=key) == first
    conflict = post(
        app_client,
        "/api/v1/submissions",
        {"assignment_id": aid, "repository_url": "https://github.com/other/repo"},
        key,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert submit(app_client, actors, aid)["attempt_no"] == 2
    assert submit(app_client, actors, aid)["attempt_no"] == 3
    response = post(
        app_client,
        "/api/v1/submissions",
        {"assignment_id": aid, "repository_url": "https://github.com/student/lab"},
    )
    assert response.json()["error"]["code"] == "SUBMISSION_LIMIT_REACHED"
    actors("teacher")
    assert (
        app_client.patch(
            f"/api/v1/assignments/{aid}", json={"date_start": "2000-01-01"}
        ).status_code
        == 409
    )
    assert (
        app_client.patch(
            f"/api/v1/assignments/{aid}", json={"date_end": "2000-01-01"}).status_code
        == 422
    )
    assert app_client.delete(f"/api/v1/assignments/{aid}").status_code == 409
    assert app_client.patch(
        f"/api/v1/courses/{cid}", json={"status": "DRAFT"}).status_code == 409
    assert app_client.patch(
        f"/api/v1/courses/{cid}", json={"status": "CLOSED"}).status_code == 200
    actors("student")
    assert submit(app_client, actors, aid, key=key) == first
    assert (
        post(
            app_client,
            "/api/v1/submissions",
            {"assignment_id": aid, "repository_url": "https://x.test"},
        ).status_code
        == 409
    )


@pytest.mark.parametrize("patch", [{}, {"title": None}, {"status": None}, {"unknown": 1}])
def test_patch_validation(app_client, actors, setup_course, patch):
    cid, _ = setup_course
    assert app_client.patch(
        f"/api/v1/courses/{cid}", json=patch).status_code == 422


def test_delete_dependencies_and_nullable_patch(app_client, actors, setup_course):
    cid, aid = setup_course
    assert (
        app_client.patch(
            f"/api/v1/assignments/{aid}", json={"description": None, "materials_url": None}
        ).status_code
        == 200
    )
    assert app_client.get("/api/v1/courses?sort=bad:desc").status_code == 422
    assert app_client.get(
        "/api/v1/courses?sort=title:wrong").status_code == 422
    assert app_client.get("/api/v1/courses?offset=100").json()["data"] == []
    actors("admin")
    assert app_client.delete(f"/api/v1/courses/{cid}").status_code == 409
    assert app_client.delete(f"/api/v1/assignments/{aid}").status_code == 204
    for name in ["student", "other"]:
        assert (
            app_client.delete(
                f"/api/v1/courses/{cid}/students/{actors.users[name].user_id}"
            ).status_code
            == 204
        )
    assert app_client.delete(f"/api/v1/courses/{cid}").status_code == 204
    assert app_client.get(f"/api/v1/courses/{cid}").status_code == 404


def test_similarity_and_review_parent(app, app_client, actors, setup_course):
    _, aid = setup_course
    one = submit(app_client, actors, aid)
    _, snap1, _, _ = complete(app, app_client, actors, one["id"])
    two = submit(app_client, actors, aid, "other")
    _, snap2, _, _ = complete(app, app_client, actors, two["id"])
    body = {"assignment_id": aid, "snapshot_ids": [
        str(snap1["id"]), str(snap2["id"])]}
    key = uuid4()
    response = post(app_client, "/api/v1/similarity-runs", body, key)
    assert response.status_code == 201, response.json()
    run = response.json()
    assert post(app_client, "/api/v1/similarity-runs", body, key).json() == run
    assert app_client.get(
        f"/api/v1/similarity-runs/{run['id']}").status_code == 200
    assert app_client.get(
        "/api/v1/similarity-runs").json()["pagination"]["total"] == 1
    assert (
        post(
            app_client, "/api/v1/similarity-runs", {**
                                                    body, "snapshot_ids": [str(snap1["id"])] * 2}
        ).status_code
        == 422
    )
    review = post(
        app_client, f"/api/v1/submissions/{one['id']}/review", {
            "mark": 80, "feedback": "ok"}
    ).json()
    assert (
        app_client.get(
            f"/api/v1/submissions/{two['id']}/review/{review['id']}").status_code == 404
    )
    assert (
        app_client.patch(
            f"/api/v1/submissions/{two['id']}/review/{review['id']}", json={"mark": 90}
        ).status_code
        == 404
    )
    actors("student")
    assert app_client.get("/api/v1/similarity-runs").status_code == 403
    assert app_client.get(
        f"/api/v1/similarity-runs/{run['id']}").status_code == 403


def test_error_format_and_correlation(app, app_client):
    rid = str(uuid4())
    for path in ["/api/v1/courses/not-a-uuid", "/unknown"]:
        response = app_client.get(path, headers={"X-Request-ID": rid})
        assert response.json()[
            "error"]["request_id"] == response.headers["X-Request-ID"] == rid
    response = app_client.get("/unknown", headers={"X-Request-ID": "invalid"})
    UUID(response.headers["X-Request-ID"])

    @app.get("/test-crash")
    async def crash():
        raise ValueError("private detail")

    response = app_client.get("/test-crash")
    assert response.status_code == 500
    assert "private detail" not in response.text
    for path in ["check-events", "similarity-events"]:
        response = app_client.post("/api/v1/webhooks/" + path)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "WEBHOOK_NOT_CONFIGURED"


def test_invalid_key_and_membership_on_replay(app_client, actors, setup_course):
    cid, aid = setup_course
    key = uuid4()
    submission = submit(app_client, actors, aid, key=key)
    assert (
        app_client.post(
            "/api/v1/submissions",
            json={"assignment_id": aid, "repository_url": "https://repo.test"},
            headers={"Idempotency-Key": key.hex},
        ).status_code
        == 422
    )
    actors("teacher")
    assert (
        app_client.delete(
            f"/api/v1/courses/{cid}/students/{submission['student_id']}").status_code
        == 204
    )
    actors("student")
    assert (
        post(
            app_client,
            "/api/v1/submissions",
            {"assignment_id": aid, "repository_url": "https://github.com/student/lab"},
            key,
        ).status_code
        == 403
    )
