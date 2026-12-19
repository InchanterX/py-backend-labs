#!/usr/bin/env python3
"""Seal the course stack credentials for the selected Kubernetes cluster."""

import argparse
import getpass
import json
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path
from urllib.parse import quote, urlsplit

NAMESPACE = "course-service"
OUTPUT = Path(__file__).resolve().parents[1] / "argocd/secrets/course-stack.sealed.yaml"


def read_secret(label):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(label)


def read_password(label):
    password = read_secret(label)
    if not password:
        raise ValueError("Пароль не может быть пустым.")
    return password


def read_url(name):
    value = input(f"{name}: ").strip()
    try:
        url = urlsplit(value)
        if url.scheme in {"http", "https"} and url.hostname:
            return value
    except ValueError:
        pass
    raise ValueError(f"{name} должен быть HTTP(S)-адресом.")


def read_webhook_secret(name):
    value = read_secret(f"{name} (Enter, чтобы пропустить): ")
    if value and len(value.encode("utf-8")) < 32:
        raise ValueError(f"{name} должен содержать минимум 32 байта.")
    return value


def seal(name, values, cert):
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "type": "Opaque",
        "stringData": values,
    }
    result = subprocess.run(
        ["kubeseal", "--scope", "strict", "--cert", str(cert), "--format", "json"],
        input=json.dumps(secret, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"Не удалось запечатать {name}. Проверьте kubeseal и сертификат.")
    try:
        sealed = json.loads(result.stdout)
    except ValueError as exc:
        raise ValueError(f"kubeseal вернул некорректный манифест для {name}.") from exc
    metadata = sealed.get("metadata", {})
    spec = sealed.get("spec", {})
    if (
        sealed.get("kind") != "SealedSecret"
        or sealed.get("apiVersion") != "bitnami.com/v1alpha1"
        or metadata.get("name") != name
        or metadata.get("namespace") != NAMESPACE
        or set(spec.get("encryptedData", {})) != set(values)
        or spec.get("template", {}).get("data")
    ):
        raise ValueError(f"kubeseal вернул неожиданные поля для {name}.")
    return json.dumps(sealed, ensure_ascii=False, indent=2)


def write_sealed(documents):
    # Write both encrypted documents together so a failed run preserves the previous file.
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=OUTPUT.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text("\n---\n".join(documents) + "\n", encoding="utf-8", newline="\n")
        temporary.replace(OUTPUT)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", help="Kubeconfig context (default: current-context)")
    parser.add_argument("--controller-namespace", default="kube-system")
    parser.add_argument("--controller-name", default="sealed-secrets-controller")
    parser.add_argument("--without-outbox", action="store_true", help="Skip HTTP executor URLs")
    options = parser.parse_args()

    try:
        for command in ("kubectl", "kubeseal"):
            if not shutil.which(command):
                raise ValueError(f"Команда {command} отсутствует в PATH.")
        if not sys.stdin.isatty():
            raise ValueError("Запустите скрипт в интерактивном терминале.")

        context = (
            options.context
            or subprocess.check_output(["kubectl", "config", "current-context"], text=True).strip()
        )
        print(f"Контекст Kubernetes: {context}. Namespace: {NAMESPACE}.")
        certificate = subprocess.check_output(
            [
                "kubeseal",
                "--context",
                context,
                "--controller-namespace",
                options.controller_namespace,
                "--controller-name",
                options.controller_name,
                "--fetch-cert",
            ]
        )

        admin_password = read_password("Пароль администратора PostgreSQL: ")
        app_password = read_password("Пароль роли course_service: ")
        service = {
            "DATABASE_URL": (
                f"postgresql+asyncpg://course_service:{quote(app_password, safe='')}"
                "@course-service-postgres:5432/course_service"
            )
        }
        if not options.without_outbox:
            for name in ("CHECKS_BASE_URL", "SIMILARITY_BASE_URL"):
                service[name] = read_url(name)
            for name in ("WEBHOOK_CHECK_SECRET", "WEBHOOK_SIMILARITY_SECRET"):
                value = read_webhook_secret(name)
                if value:
                    service[name] = value
            if service.get("WEBHOOK_CHECK_SECRET") and (
                service["WEBHOOK_CHECK_SECRET"] == service.get("WEBHOOK_SIMILARITY_SECRET")
            ):
                raise ValueError("Секреты webhook должны отличаться.")

        postgres = {"POSTGRES_PASSWORD": admin_password, "POSTGRES_APP_PASSWORD": app_password}
        with tempfile.TemporaryDirectory() as directory:
            cert = Path(directory) / "controller.pem"
            cert.write_bytes(certificate)
            write_sealed(
                [
                    seal("course-postgres-env", postgres, cert),
                    seal("course-service-env", service, cert),
                ]
            )
        print(f"Записан {OUTPUT}. Добавьте этот файл в коммит.")
    except (KeyboardInterrupt, EOFError):
        return 130
    except (ValueError, OSError, subprocess.CalledProcessError, getpass.GetPassWarning) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
