from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.assignments import Assignment, AssignmentCreate, AssignmentEdit, Assignments
from src.core.services.assignments import AssignmentsService
from src.web.dependencies import service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[AssignmentsService, Depends(
    service_dependency(AssignmentsService))]
assignments_router = APIRouter(prefix=API_PREFIX, tags=["Assignments"])


@assignments_router.post(
    "/assignments",
    response_model=Assignment,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Создать задание",
)
async def create_assignment(cases: UseCases, body: AssignmentCreate, key: IdempotencyKeyHeader):
    return await cases.create(body_data(body), key)


@assignments_router.get(
    "/assignments",
    response_model=Assignments,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить список заданий",
)
async def list_assignments(cases: UseCases, page: PageQuery, course_id: UUID | None = None):
    return await cases.list(page, course_id)


@assignments_router.get(
    "/assignments/{id}",
    response_model=Assignment,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить задание по идентификатору",
)
async def get_assignment(cases: UseCases, id: UUID):
    return await cases.get(id)


@assignments_router.patch(
    "/assignments/{id}",
    response_model=Assignment,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Изменить задание",
)
async def update_assignment(cases: UseCases, id: UUID, body: AssignmentEdit):
    return await cases.update(id, body_data(body))


@assignments_router.delete(
    "/assignments/{id}",
    response_model=None,
    status_code=204,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Удалить задание",
)
async def delete_assignment(cases: UseCases, id: UUID):
    return await cases.delete(id)
