from src.core import entities as e
from src.core.errors import DomainError
from src.core.services.common import Service, query_page, required


class StudentsService(Service):
    async def add(self, course_id, data, key):
        async with self.transaction() as uow:
            course = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            self.manage(course)

            async def create():
                if course.status == "CLOSED":
                    raise DomainError(409, "INVALID_STATE")
                if await uow.enrollments.find(course_id=course_id, student_id=data["student_id"]):
                    raise DomainError(409, "DUPLICATE_ENROLLMENT")
                row = e.Enrollment(course_id=course_id, **data)
                await uow.enrollments.add(row)
                return row

            return await self.create_once(
                uow, key, f"/api/v1/courses/{course_id}/students", data, create
            )

    async def list(self, course_id, page):
        async with self.transaction() as uow:
            course = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            self.manage(course)
            return await query_page(uow, "enrollments", self.user, page, course_id=course_id)

    async def remove(self, course_id, student_id):
        async with self.transaction() as uow:
            course = await required(uow.courses, course_id, "COURSE_NOT_FOUND", for_update=True)
            self.manage(course)
            rows = await uow.enrollments.find(course_id=course_id, student_id=student_id)
            if not rows:
                raise DomainError(404, "ENROLLMENT_NOT_FOUND")
            await uow.enrollments.remove(rows[0].id)
