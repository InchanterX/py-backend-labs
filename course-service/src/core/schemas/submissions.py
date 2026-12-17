from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, Field, HttpUrl

from src.core.schemas.common import BaseInputModel, BaseSchemaModel, Pagination


class SubmissionStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Submission(BaseSchemaModel):
    id: UUID
    assignment_id: UUID
    student_id: UUID
    attempt_no: int = Field(ge=1)
    submitted_at: AwareDatetime
    repository_url: HttpUrl
    status: SubmissionStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime


class SubmissionCreate(BaseInputModel):
    assignment_id: UUID
    repository_url: HttpUrl


class Submissions(BaseSchemaModel):
    data: list[Submission]
    pagination: Pagination


class Artifact(BaseSchemaModel):
    run_id: UUID
    artifacts_url: HttpUrl


class Artifacts(BaseSchemaModel):
    submission_id: UUID
    data: list[Artifact]
