from dataclasses import replace

from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import Role
from src.core.services.common import Service, paginate, required


class AssignmentsService(Service):
    @staticmethod
    def dates(row):
        if row.date_end < row.date_start:
            raise DomainError(422, "VALIDATION_ERROR",
                              "date_end must not precede date_start")

    async def create(self, data, key):
        async with self.transaction() as uow:
            course = await required(uow.courses, data["course_id"], "COURSE_NOT_FOUND")
            self.manage(course)

            async def create():
                if course.status == "CLOSED":
                    raise DomainError(409, "INVALID_STATE")
                row = e.Assignment(**data)
                self.dates(row)
                await uow.assignments.add(row)
                return row

            return await self.create_once(uow, key, "/api/v1/assignments", data, create)

    async def list(self, page, course_id=None):
        self.role(Role.ADMIN, Role.PROFESSOR, Role.STUDENT)
        async with self.transaction() as uow:
            if course_id:
                course = await required(uow.courses, course_id, "COURSE_NOT_FOUND")
                await self.view(uow, course)
            rows = []
            for row in await uow.assignments.find():
                course = await required(uow.courses, row.course_id, "COURSE_NOT_FOUND")
                if (course_id is None or row.course_id == course_id) and await self.sees(
                    uow, course
                ):
                    rows.append(row)
            return paginate(rows, page, ("title",))

    async def get(self, assignment_id):
        async with self.transaction() as uow:
            row, course = await self.assignment(uow, assignment_id)
            await self.view(uow, course)
            return row

    async def update(self, assignment_id, data):
        async with self.transaction() as uow:
            row, course = await self.assignment(uow, assignment_id)
            self.manage(course)
            if course.status == "CLOSED":
                raise DomainError(409, "INVALID_STATE")
            updated = replace(row, **data, updated_at=e.utcnow())
            self.dates(updated)
            if await uow.submissions.find(assignment_id=row.id) and (
                updated.date_start != row.date_start
                or updated.date_end < row.date_end
                or updated.submit_limit < row.submit_limit
            ):
                raise DomainError(409, "INVALID_STATE")
            await uow.assignments.save(updated)
            return updated

    async def delete(self, assignment_id):
        async with self.transaction() as uow:
            row, course = await self.assignment(uow, assignment_id)
            self.manage(course)
            if course.status == "CLOSED":
                raise DomainError(409, "INVALID_STATE")
            if await uow.submissions.find(assignment_id=row.id) or await uow.similarities.find(
                assignment_id=row.id
            ):
                raise DomainError(409, "DEPENDENCIES_EXIST")
            await uow.assignments.remove(row.id)
