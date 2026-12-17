from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.checks import CheckRun, CheckRuns
from src.core.services.checks import ChecksService
from src.web.dependencies import service_dependency
from src.web.routers.common import API_PREFIX, IdempotencyKeyHeader, PageQuery, error_responses

UseCases = Annotated[ChecksService, Depends(service_dependency(ChecksService))]
checks_router = APIRouter(prefix=API_PREFIX, tags=["Checks"])


@checks_router.get(
    "/submissions/{id}/checks",
    response_model=CheckRuns,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="История запусков проверки",
)
async def list_checks(cases: UseCases, id: UUID, page: PageQuery):
    return await cases.list(id, page)


@checks_router.post(
    "/submissions/{id}/checks",
    response_model=CheckRun,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Повторить проверку сдачи",
)
async def retry_check(cases: UseCases, id: UUID, key: IdempotencyKeyHeader):
    return await cases.retry(id, key)
