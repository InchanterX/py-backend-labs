import functools
from typing import Literal, final
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# BaseSettings is a BaseModel object that search for the fields for itself in several sources:
# 1. Explicitly given arguments (Settings(app=...))
# 2. OS environment variabls
# 3. .env file
# 4. Default class values
# It allow to make a unified class that can be used in different envirments with different values.
# SettingsConfigDict is technicaly just a Dict but with determined keys that can be seen in IDE
# hints.
# Always assigns to model_config variable of a class to setup its behaviors.
# - env_file=".env" - read vars from file (route determines from the program starting point)
# - env_file_encoding="utf-8" - files' encoding
# - env_nested_delimiter="__" - how to split nesting levels
# - extra="ignore" - unrelated variables in .env are ignored.
#     APP__TITLE is mapped to app.title.


class AppSettings(BaseModel):
    title: str = "Course service"
    description: str = "Course service API"
    summary: str = "Course service summary"
    version: str = "1.0.0"
    contact: dict[str, str] = Field(
        default_factory=lambda: {
            "name": "Тех. поддержка", "email": "support@yandex.ru"}
    )
    servers: list[dict[str, str]] = Field(
        default_factory=lambda: [
            {"url": "/", "description": "Current server"}
        ]
    )
    debug: bool = False
    docs_url: str | None = "/docs"
    redoc_url: str | None = "/redoc"
    openapi_url: str | None = "/openapi.json"
    root_path: str = ""


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AUTH_", env_file=".env", extra="ignore")

    provider: Literal["mock", "keycloak"] = "keycloak"
    mock_user_id: UUID = UUID("22222222-2222-2222-2222-222222222222")
    mock_roles: str = "student"
    keycloak_issuer: HttpUrl | None = None
    keycloak_audience: str | None = None
    timeout_seconds: float = Field(default=5, gt=0)
    jwks_cache_seconds: float = Field(default=300, gt=0)

    @model_validator(mode="after")
    def check_provider(self):
        if self.provider == "keycloak" and not (self.keycloak_issuer and self.keycloak_audience):
            raise ValueError(
                "Keycloak requires AUTH_KEYCLOAK_ISSUER and AUTH_KEYCLOAK_AUDIENCE")
        roles = {value.strip() for value in self.mock_roles.split(",")}
        if not roles or not roles <= {"admin", "professor", "student"}:
            raise ValueError(
                "AUTH_MOCK_ROLES must contain admin, professor or student")
        return self


@final
class Settings(BaseSettings):
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://course_service:course_service@localhost:5432/course_service"
    )
    database_schema: str = Field(
        default="public", pattern=r"^[a-z_][a-z0-9_]*$")
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)
    app: AppSettings = Field(default_factory=AppSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    transaction_timeout_seconds: float = Field(default=5, gt=0)
    checks_base_url: HttpUrl | None = None
    checks_timeout_seconds: float = Field(default=5, gt=0)
    checks_concurrency: int = Field(default=10, ge=1)
    similarity_base_url: HttpUrl | None = None
    outbox_enabled: bool = False
    outbox_mode: Literal["local", "celery"] = "local"
    outbox_max_attempts: int = Field(default=5, ge=1)
    outbox_poll_interval_seconds: float = Field(
        default=1, gt=0, allow_inf_nan=False)
    outbox_lease_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    outbox_send_timeout_seconds: float = Field(
        default=5, gt=0, allow_inf_nan=False)
    outbox_shutdown_timeout_seconds: float = Field(
        default=5, gt=0, allow_inf_nan=False)
    outbox_retry_base_seconds: float = Field(
        default=2, gt=0, allow_inf_nan=False)
    outbox_retry_max_seconds: float = Field(
        default=60, gt=0, allow_inf_nan=False)

    celery_broker_url: SecretStr | None = None
    celery_worker_concurrency: int = Field(default=2, ge=1)
    redis_url: SecretStr | None = None
    redis_key_prefix: str = Field(
        default="course-service", pattern=r"^[a-zA-Z0-9:_-]+$")
    redis_timeout_seconds: float = Field(
        default=0.1, gt=0, allow_inf_nan=False)
    cache_enabled: bool = False
    cache_ttl_seconds: int = Field(default=60, ge=1)
    rate_limit_enabled: bool = False
    rate_limit_requests: int = Field(default=120, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)

    similarity_concurrency: int = Field(default=10, ge=1)
    http_failure_threshold: int = Field(default=5, ge=1)
    http_recovery_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    http_connect_timeout_seconds: float = Field(
        default=2, gt=0, allow_inf_nan=False)
    http_pool_timeout_seconds: float = Field(
        default=1, gt=0, allow_inf_nan=False)
    http_retry_after_max_seconds: float = Field(
        default=3600, gt=0, allow_inf_nan=False)

    webhook_check_secret: SecretStr | None = None
    webhook_similarity_secret: SecretStr | None = None
    webhook_tolerance_seconds: int = Field(default=300, ge=1)
    webhook_max_body_bytes: int = Field(default=1048576, ge=1, le=1048576)

    @model_validator(mode="after")
    def check_outbox(self):
        for secret in (self.webhook_check_secret, self.webhook_similarity_secret):
            if secret is not None and len(secret.get_secret_value().encode()) < 32:
                raise ValueError(
                    "Webhook secrets must contain at least 32 bytes")
        if (
            self.webhook_check_secret is not None
            and self.webhook_check_secret == self.webhook_similarity_secret
        ):
            raise ValueError("Webhook sources require different secrets")
        if make_url(self.database_url.get_secret_value()).drivername != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must use postgresql+asyncpg")
        if self.outbox_retry_max_seconds < self.outbox_retry_base_seconds:
            raise ValueError(
                "OUTBOX_RETRY_MAX_SECONDS must be at least OUTBOX_RETRY_BASE_SECONDS")
        if (
            self.outbox_lease_seconds
            <= self.outbox_send_timeout_seconds + self.transaction_timeout_seconds
        ):
            raise ValueError(
                "OUTBOX_LEASE_SECONDS must exceed send and transaction timeouts combined"
            )
        if self.outbox_enabled and not (self.checks_base_url and self.similarity_base_url):
            raise ValueError(
                "Outbox requires CHECKS_BASE_URL and SIMILARITY_BASE_URL")
        if self.outbox_enabled and self.outbox_mode == "celery" and not self.celery_broker_url:
            raise ValueError("Celery Outbox requires CELERY_BROKER_URL")
        if (self.cache_enabled or self.rate_limit_enabled) and not self.redis_url:
            raise ValueError("Redis features require REDIS_URL")
        return self

    model_config = SettingsConfigDict(
        extra="ignore",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings():
    return Settings()
