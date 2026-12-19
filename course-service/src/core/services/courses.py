from uuid import UUID

from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import Role
from src.core.ports import CourseListCache
from src.core.schemas.common import PageParams
from src.core.schemas.courses import Courses, CourseStatus
from src.core.services.common import Service, page_order, query_page, required


class CoursesService(Service):
    async def create(self, data: dict, key: UUID):
        self.role(Role.ADMIN)
        async with self.transaction() as uow:

            async def create():
                if data.get("status", "DRAFT") != "DRAFT":
                    raise DomainError(409, "INVALID_STATE", "Course must start in DRAFT")
                row = e.Course(**data)
                await uow.courses.add(row)
                return row

            return await self.create_once(uow, key, "/api/v1/courses", data, create)

    async def list(
        self,
        page: PageParams,
        status: CourseStatus | None = None,
        cache: CourseListCache | None = None,
    ):
        self.role(Role.ADMIN, Role.PROFESSOR, Role.STUDENT)
        if cache is None:
            return await self._list_page(page, status)
        field, direction = page_order(page, ("title",))
        async with self.transaction() as uow:
            revision = await uow.pages.course_list_revision()
        roles = ",".join(sorted(self.user.roles))
        key = (
            f"{revision}:{self.user.user_id}:{roles}:{page.offset}:{page.limit}:"
            f"{status or ''}:{field}:{direction}"
        )
        cached = await cache.get(key)
        if cached is not None:
            return cached
        result = Courses.model_validate(await self._list_page(page, status))
        await cache.put(key, result)
        return result

    async def _list_page(self, page, status):
        async with self.transaction() as uow:
            return await query_page(uow, "courses", self.user, page, ("title",), status=status)

    async def get(self, course_id):
        async with self.transaction() as uow:
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            await self.view(uow, row)
            return row

    async def update(self, course_id, data):
        async with self.transaction() as uow:
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            self.manage(row)
            if "teacher_id" in data:
                self.role(Role.ADMIN)
            status = data.get("status", row.status)
            if status != row.status and (row.status, status) not in {
                ("DRAFT", "ACTIVE"),
                ("ACTIVE", "CLOSED"),
            }:
                raise DomainError(409, "INVALID_STATE")
            for k, v in data.items():
                setattr(row, k, v)
            row.updated_at = e.utcnow()
            await uow.courses.save(row)
            return row

    async def delete(self, course_id):
        self.role(Role.ADMIN)
        async with self.transaction() as uow:
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            if await uow.assignments.find(course_id=row.id) or await uow.enrollments.find(
                course_id=row.id
            ):
                raise DomainError(409, "DEPENDENCIES_EXIST")
            await uow.courses.remove(row.id)
