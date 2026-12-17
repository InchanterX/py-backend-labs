from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.reviews import Review, ReviewCreate, ReviewEdit, Reviews
from src.core.services.reviews import ReviewsService
from src.web.dependencies import service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[ReviewsService, Depends(
    service_dependency(ReviewsService))]
reviews_router = APIRouter(prefix=API_PREFIX, tags=["Reviews"])


@reviews_router.post(
    "/submissions/{id}/review",
    response_model=Review,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Создать проверку отправки",
)
async def create_review(cases: UseCases, id: UUID, body: ReviewCreate, key: IdempotencyKeyHeader):
    return await cases.create(id, body_data(body), key)


@reviews_router.get(
    "/submissions/{id}/review",
    response_model=Reviews,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить список проверок отправки",
)
async def list_reviews(cases: UseCases, id: UUID, page: PageQuery):
    return await cases.list(id, page)


@reviews_router.get(
    "/submissions/{id}/review/{review_id}",
    response_model=Review,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить проверку по идентификатору",
)
async def get_review(cases: UseCases, id: UUID, review_id: UUID):
    return await cases.get(id, review_id)


@reviews_router.patch(
    "/submissions/{id}/review/{review_id}",
    response_model=Review,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Изменить проверку",
)
async def update_review(cases: UseCases, id: UUID, review_id: UUID, body: ReviewEdit):
    return await cases.update(id, review_id, body_data(body))
