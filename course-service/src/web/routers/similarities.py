from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.checks import SimilarityRun, SimilarityRunCreate, SimilarityRuns
from src.core.services.similarities import SimilaritiesService
from src.web.dependencies import service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[SimilaritiesService, Depends(
    service_dependency(SimilaritiesService))]
similarities_router = APIRouter(prefix=API_PREFIX, tags=["Similarity"])


@similarities_router.post(
    "/similarity-runs",
    response_model=SimilarityRun,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Запустить анализ сходства",
)
async def create_similarity(cases: UseCases, body: SimilarityRunCreate, key: IdempotencyKeyHeader):
    return await cases.create(body_data(body), key)


@similarities_router.get(
    "/similarity-runs",
    response_model=SimilarityRuns,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="История анализов сходства",
)
async def list_similarities(cases: UseCases, page: PageQuery, assignment_id: UUID | None = None):
    return await cases.list(page, assignment_id)


@similarities_router.get(
    "/similarity-runs/{id}",
    response_model=SimilarityRun,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить анализ сходства",
)
async def get_similarity(cases: UseCases, id: UUID):
    return await cases.get(id)
