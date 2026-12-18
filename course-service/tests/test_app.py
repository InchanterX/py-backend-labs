import uuid
from pathlib import Path

import pytest
import yaml

OPENAPI_SPEC = Path(__file__).parent.parent / "openapi.yaml"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def spec_operations():
    with open(OPENAPI_SPEC, encoding="UTF-8") as file:
        spec = yaml.safe_load(file)
    return [
        (method, path)
        for path, item in spec["paths"].items()
        for method in item
        if method in HTTP_METHODS
    ]


@pytest.mark.parametrize(
    "url_path,status,response_json",
    (("/", 404, {"detail": "Not Found"}), ("/api/v1/health", 200, {"healthy": True})),
)
def test_get(app_client, url_path, status, response_json):
    response = app_client.get(url_path)
    assert response.status_code == status
    if status < 400:
        assert response.json() == response_json
    else:
        assert response.json()["error"]["status"] == status
        assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


def test_get_openapi(app_client):
    response = app_client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json().get("openapi") == "3.1.0"


def test_get_swagger(app_client):
    response = app_client.get("/docs")
    assert response.status_code == 200
    assert "<!DOCTYPE html>" in response.text


@pytest.mark.parametrize("method,path", spec_operations())
def test_spec_operation_registered(app_client, method, path):
    paths = app_client.get("/openapi.json").json()["paths"]
    assert method in paths.get(path, {})


@pytest.mark.parametrize(
    "method,path,status",
    (
        ("get", "/api/v1/courses", 200),
        ("get", f"/api/v1/courses/{uuid.uuid4()}", 404),
        ("delete", f"/api/v1/submissions/{uuid.uuid4()}", 405),
        ("get", f"/api/v1/submissions/{uuid.uuid4()}/review", 404),
    ),
)
def test_resource_responses(app_client, method, path, status):
    response = app_client.request(method, path)
    assert response.status_code == status


def test_create_course_requires_idempotency_key(app_client):
    body = {"title": "Python backend course", "teacher_id": str(uuid.uuid4())}
    response = app_client.post("/api/v1/courses", json=body)
    assert response.status_code == 422


def test_create_course_forbids_extra_fields(app_client):
    body = {"title": "Python backend course", "teacher_id": str(uuid.uuid4()), "extra": 1}
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    response = app_client.post("/api/v1/courses", json=body, headers=headers)
    assert response.status_code == 422


def test_list_courses_validates_limit(app_client):
    response = app_client.get("/api/v1/courses", params={"limit": 1000})
    assert response.status_code == 422


def resolve_schema(document, value):
    if "$ref" not in value:
        return value
    target = document
    for part in value["$ref"][2:].split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


@pytest.mark.parametrize("method,path", spec_operations())
def test_contract_statuses_parameters_and_body(app_client, method, path):
    spec = yaml.safe_load(OPENAPI_SPEC.read_text(encoding="utf-8"))
    runtime = app_client.get("/openapi.json").json()
    expected = spec["paths"][path][method]
    actual = runtime["paths"][path][method]
    assert set(actual["responses"]) <= set(expected["responses"])
    expected_params = {}
    for value in spec["paths"][path].get("parameters", []) + expected.get("parameters", []):
        param = resolve_schema(spec, value)
        expected_params[param["in"], param["name"].lower()] = param
    # Signature is expressed as a security scheme in the static contract.
    for requirement in expected.get("security", []):
        for scheme in requirement:
            auth = spec["components"]["securitySchemes"][scheme]
            if auth["type"] == "apiKey":
                expected_params[auth["in"], auth["name"].lower()] = {"required": True}
    actual_params = {(p["in"], p["name"].lower()): p for p in actual.get("parameters", [])}
    assert actual_params.keys() == expected_params.keys()
    for key, param in actual_params.items():
        assert param.get("required", False) == expected_params[key].get("required", False)
    assert ("requestBody" in actual) == ("requestBody" in expected)
    if "requestBody" in actual:
        expected_schema = resolve_schema(
            spec, expected["requestBody"]["content"]["application/json"]["schema"]
        )
        actual_schema = resolve_schema(
            runtime, actual["requestBody"]["content"]["application/json"]["schema"]
        )
        assert set(actual_schema.get("required", [])) == set(expected_schema.get("required", []))
        assert actual_schema.get("additionalProperties") == expected_schema.get(
            "additionalProperties"
        )
