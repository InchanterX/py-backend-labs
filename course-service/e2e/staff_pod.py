"""Generate a private E2E staff pod from the deployed course-service template."""

import json
import os
import sys
from uuid import UUID

DEFAULT_STAFF_ID = "11111111-1111-1111-1111-111111111111"


def staff_pod(deployment):
    template = deployment["spec"]["template"]["spec"]
    api = next(
        container for container in template["containers"] if container["name"] == "course-service"
    )
    settings = {
        "AUTH_PROVIDER": "mock",
        "AUTH_MOCK_USER_ID": str(UUID(os.getenv("E2E_STAFF_ID", DEFAULT_STAFF_ID))),
        "AUTH_MOCK_ROLES": "admin",
        "OUTBOX_ENABLED": "false",
        "CACHE_ENABLED": "false",
        "RATE_LIMIT_ENABLED": "false",
    }
    api["env"] = [entry for entry in api.get("env", []) if entry["name"] not in settings]
    api["env"].extend({"name": name, "value": value} for name, value in settings.items())
    api["command"] = ["python", "-m", "uvicorn"]
    api["args"] = ["src.main:app", "--host", "127.0.0.1", "--port", "8000"]
    api.pop("startupProbe", None)
    api.pop("livenessProbe", None)
    api["readinessProbe"] = {
        "exec": {
            "command": [
                "python",
                "-c",
                'from urllib.request import urlopen; urlopen("http://127.0.0.1:8000/api/v1/health")',
            ],
        },
        "periodSeconds": 2,
    }
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": "course-service-e2e-staff",
            "namespace": deployment["metadata"]["namespace"],
            # Use the existing PostgreSQL NetworkPolicy entry for migration pods.
            # The public course-service Service selects a different label.
            "labels": {"app.kubernetes.io/name": "course-service-migrate"},
        },
        "spec": {**template, "containers": [api], "restartPolicy": "Never"},
    }


if __name__ == "__main__":
    json.dump(staff_pod(json.load(sys.stdin)), sys.stdout)
