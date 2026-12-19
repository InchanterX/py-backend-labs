from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from src.core.ports import CourseListCache
from src.core.schemas.courses import Course, CourseCreate, CourseEdit, Courses, CourseStatus
from src.core.services.courses import CoursesService
from src.web.dependencies import get_course_list_cache, service_dependency
from src.web.routers.common import (
    API_PREFIX,
    IdempotencyKeyHeader,
    PageQuery,
    body_data,
    error_responses,
)

UseCases = Annotated[CoursesService, Depends(
    service_dependency(CoursesService))]
courses_router = APIRouter(prefix=API_PREFIX, tags=["Courses"])


@courses_router.get(
    "/courses",
    response_model=Courses,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить список доступных курсов",
)
async def list_courses(
    cases: UseCases,
    page: PageQuery,
    cache: Annotated[CourseListCache | None, Depends(get_course_list_cache)],
    status: CourseStatus | None = None,
):
    return await cases.list(page, status, cache)


@courses_router.post(
    "/courses",
    response_model=Course,
    status_code=201,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Создать новый курс",
)
async def create_course(cases: UseCases, body: CourseCreate, key: IdempotencyKeyHeader):
    return await cases.create(body_data(body), key)


@courses_router.get(
    "/courses/{id}",
    response_model=Course,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Получить курс по идентификатору",
)
async def get_course(cases: UseCases, id: UUID):
    return await cases.get(id)


@courses_router.patch(
    "/courses/{id}",
    response_model=Course,
    status_code=200,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Изменить курс",
)
async def update_course(cases: UseCases, id: UUID, body: CourseEdit):
    return await cases.update(id, body_data(body))


@courses_router.delete(
    "/courses/{id}",
    response_model=None,
    status_code=204,
    responses=error_responses(401, 403, 404, 409, 422, 500, 503),
    summary="Удалить курс",
)
async def delete_course(cases: UseCases, id: UUID):
    return await cases.delete(id)
