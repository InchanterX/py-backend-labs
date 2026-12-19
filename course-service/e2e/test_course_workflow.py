import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

STATE_FILE = Path(os.getenv("E2E_STATE_FILE", str(Path(__file__).with_name(".state.json"))))
DEFAULT_STAFF_ID = "11111111-1111-1111-1111-111111111111"
DEFAULT_STUDENT_ID = "22222222-2222-2222-2222-222222222222"


def api(variable):
    base_url = os.getenv(variable)
    if not base_url:
        pytest.fail(f"Укажите {variable}. Команды запуска есть в e2e/README.md.")
    return httpx.Client(base_url=base_url.rstrip("/") + "/api/v1/", timeout=15)


def request(client, method, path, status, *, body=None, key=None, params=None):
    headers = {"Idempotency-Key": key or str(uuid4())} if method == "POST" else {}
    response = client.request(method, path, json=body, headers=headers, params=params)
    summary = f"{method} /api/v1/{path} -> {response.status_code}"
    print(summary)
    try:
        payload = response.json()
    except ValueError:
        pytest.fail(f"{summary}. API должен вернуть JSON.")
    error = payload.get("error", {}).get("code") if isinstance(payload, dict) else None
    expected = f"ожидали {status}, код ошибки {error or '—'}"
    assert response.status_code == status, f"{summary}, {expected}"
    return payload


def save_state(state):
    temporary = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temporary.replace(STATE_FILE)


def test_staff_creates_course():
    staff_id = str(UUID(os.getenv("E2E_STAFF_ID", DEFAULT_STAFF_ID)))
    student_id = str(UUID(os.getenv("E2E_STUDENT_ID", DEFAULT_STUDENT_ID)))
    assert staff_id != student_id, "Для администратора и студента нужны разные mock UUID."
    today = datetime.now(UTC).date()
    title = f"E2E backend course {uuid4().hex[:8]}"

    with api("E2E_STAFF_BASE_URL") as client:
        assert request(client, "GET", "health", 200) == {"healthy": True}
        course = request(
            client, "POST", "courses", 201, body={"title": title, "teacher_id": staff_id}
        )
        assert course["title"] == title and course["status"] == "DRAFT"
        assert course["teacher_id"] == staff_id
        course_path = f"courses/{course['id']}"
        students_path = f"{course_path}/students"
        enrollment = request(client, "POST", students_path, 201, body={"student_id": student_id})
        assert enrollment["course_id"] == course["id"] and enrollment["student_id"] == student_id
        assert any(
            row["student_id"] == student_id
            for row in request(client, "GET", students_path, 200)["data"]
        )
        assignment = request(
            client,
            "POST",
            "assignments",
            201,
            body={
                "course_id": course["id"],
                "title": "E2E test assignment",
                "submit_limit": 3,
                "date_start": str(today - timedelta(days=1)),
                "date_end": str(today + timedelta(days=7)),
            },
        )
        assert assignment["course_id"] == course["id"] and assignment["submit_limit"] == 3
        active = request(client, "PATCH", course_path, 200, body={"status": "ACTIVE"})
        assert active["status"] == "ACTIVE"

    save_state(
        {
            "course_id": course["id"],
            "assignment_id": assignment["id"],
            "student_id": student_id,
            "submission_key": str(uuid4()),
        }
    )
    print(f"Курс и задание подготовлены. Данные для второго теста в {STATE_FILE.name}.")


def test_student_submits_assignment():
    if not STATE_FILE.exists():
        pytest.fail("Сначала запустите test_staff_creates_course.")
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    course_path = f"courses/{state['course_id']}"
    assignment_id = state["assignment_id"]
    body = {
        "assignment_id": assignment_id,
        "repository_url": "https://example.invalid/e2e/solution",
    }
    key = state["submission_key"]

    with api("E2E_STUDENT_BASE_URL") as client:
        assert request(client, "GET", "health", 200) == {"healthy": True}
        course = request(client, "GET", course_path, 200)
        assert course["id"] == state["course_id"] and course["status"] == "ACTIVE"
        assignment = request(client, "GET", f"assignments/{assignment_id}", 200)
        assert assignment["id"] == assignment_id and assignment["course_id"] == course["id"]
        forbidden = request(client, "GET", f"{course_path}/students", 403)
        assert forbidden["error"]["code"] == "FORBIDDEN_NOT_COURSE_MEMBER"

        submission = request(client, "POST", "submissions", 201, body=body, key=key)
        assert submission["student_id"] == state["student_id"]
        assert submission["assignment_id"] == assignment_id and submission["attempt_no"] == 1
        stored = request(client, "GET", f"submissions/{submission['id']}", 200)
        assert stored["id"] == submission["id"] and stored["student_id"] == state["student_id"]
        replay = request(client, "POST", "submissions", 201, body=body, key=key)
        assert replay["id"] == submission["id"] and replay["attempt_no"] == 1
        own_submissions = request(
            client, "GET", "submissions", 200, params={"assignment_id": assignment_id}
        )
        assert [row["id"] for row in own_submissions["data"]] == [submission["id"]]
