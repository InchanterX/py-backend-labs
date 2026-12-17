from uuid import UUID

from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import Role
from src.core.services.common import Service, paginate, required


class CoursesService(Service):
    async def create(self, data: dict, key: UUID):
        self.role(Role.ADMIN)
        async with self.transaction() as uow:

            async def create():
                if data.get("status", "DRAFT") != "DRAFT":
                    raise DomainError(409, "INVALID_STATE",
                                      "Course must start in DRAFT")
                row = e.Course(**data)
                await uow.courses.add(row)
                return row

            return await self.create_once(uow, key, "/api/v1/courses", data, create)

    async def list(self, page, status=None):
        self.role(Role.ADMIN, Role.PROFESSOR, Role.STUDENT)
        async with self.transaction() as uow:
            rows = [
                r
                for r in await uow.courses.find()
                if (status is None or r.status == status) and await self.sees(uow, r)
            ]
            return paginate(rows, page, ("title",))

    async def get(self, course_id):
        async with self.transaction() as uow:
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND")
            await self.view(uow, row)
            return row

    async def update(self, course_id, data):
        async with self.transaction() as uow:
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND")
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
            row = await required(uow.courses, course_id, "COURSE_NOT_FOUND")
            if await uow.assignments.find(course_id=row.id) or await uow.enrollments.find(
                course_id=row.id
            ):
                raise DomainError(409, "DEPENDENCIES_EXIST")
            await uow.courses.remove(row.id)
