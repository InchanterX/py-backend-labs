from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import AwareDatetime, Field, HttpUrl

from src.core.schemas.common import BaseInputModel, BaseSchemaModel, Pagination


class RunStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class SourceSnapshot(BaseSchemaModel):
    id: UUID
    submission_id: UUID
    storage_url: HttpUrl
    commit_sha: str = Field(min_length=1)
    checksum: str = Field(min_length=1)
    created_at: AwareDatetime


class CheckRun(BaseSchemaModel):
    id: UUID
    submission_id: UUID
    snapshot_id: UUID | None = None
    status: RunStatus
    result: dict[str, Any] | None = None
    artifacts_url: HttpUrl | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class CheckRuns(BaseSchemaModel):
    data: list[CheckRun]
    pagination: Pagination


class SimilarityRun(BaseSchemaModel):
    id: UUID
    assignment_id: UUID
    snapshot_ids: list[UUID]
    status: RunStatus
    result: dict[str, Any] | None = None
    artifacts_url: HttpUrl | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class SimilarityRunCreate(BaseInputModel):
    assignment_id: UUID
    snapshot_ids: list[UUID] = Field(min_length=2)


class SimilarityRuns(BaseSchemaModel):
    data: list[SimilarityRun]
    pagination: Pagination


class CheckResult(BaseInputModel):
    status: RunStatus
    result: dict[str, Any] | None = None
    artifacts_url: HttpUrl | None = None
    snapshot: SourceSnapshot | None = None
