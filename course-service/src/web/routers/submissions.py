from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.checks import SourceSnapshot
from src.core.schemas.submissions import Artifacts, Submission, SubmissionCreate, Submissions
from src.core.services.submissions import SubmissionsService
from src.web.dependencies import service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[SubmissionsService, Depends(
    service_dependency(SubmissionsService))]
submissions_router = APIRouter(prefix=API_PREFIX, tags=["Submissions"])


@submissions_router.post(
    "/submissions",
    response_model=Submission,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Отправить решение на проверку",
)
async def create_submission(cases: UseCases, body: SubmissionCreate, key: IdempotencyKeyHeader):
    return await cases.create(body_data(body), key)


@submissions_router.get(
    "/submissions",
    response_model=Submissions,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Список доступных сдач",
)
async def list_submissions(
    cases: UseCases,
    page: PageQuery,
    assignment_id: UUID | None = None,
    student_id: UUID | None = None,
):
    return await cases.list(page, assignment_id, student_id)


@submissions_router.get(
    "/submissions/{id}",
    response_model=Submission,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить отправку по идентификатору",
)
async def get_submission(cases: UseCases, id: UUID):
    return await cases.get(id)


@submissions_router.get(
    "/submissions/{id}/artifacts",
    response_model=Artifacts,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить артефакты отправки",
)
async def get_artifacts(cases: UseCases, id: UUID):
    return await cases.artifacts(id)


@submissions_router.get(
    "/submissions/{id}/snapshot",
    response_model=SourceSnapshot,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить метаданные снимка",
)
async def get_snapshot(cases: UseCases, id: UUID):
    return await cases.snapshot(id)
