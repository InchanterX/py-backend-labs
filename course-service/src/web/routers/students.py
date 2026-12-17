from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.schemas.students import Student, StudentAdd, Students
from src.core.services.students import StudentsService
from src.web.dependencies import service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[StudentsService, Depends(
    service_dependency(StudentsService))]
students_router = APIRouter(prefix=API_PREFIX, tags=["Students"])


@students_router.post(
    "/courses/{id}/students",
    response_model=Student,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Записать студента на курс",
)
async def add_student(cases: UseCases, id: UUID, body: StudentAdd, key: IdempotencyKeyHeader):
    return await cases.add(id, body_data(body), key)


@students_router.get(
    "/courses/{id}/students",
    response_model=Students,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить список студентов курса",
)
async def list_students(cases: UseCases, id: UUID, page: PageQuery):
    return await cases.list(id, page)


@students_router.delete(
    "/courses/{id}/students/{student_id}",
    response_model=None,
    status_code=204,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Отчислить студента с курса",
)
async def remove_student(cases: UseCases, id: UUID, student_id: UUID):
    return await cases.remove(id, student_id)
