from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import Role
from src.core.services.common import Service, paginate


class SubmissionsService(Service):
    async def create(self, data, key):
        self.role(Role.STUDENT)
        async with self.transaction() as uow:
            assignment, course = await self.assignment(uow, data["assignment_id"])
            if not await uow.enrollments.find(course_id=course.id, student_id=self.user.user_id):
                raise DomainError(403, "FORBIDDEN_NOT_COURSE_MEMBER")

            async def create():
                if course.status != "ACTIVE":
                    raise DomainError(409, "INVALID_STATE")
                if not assignment.date_start <= e.utcnow().date() <= assignment.date_end:
                    raise DomainError(409, "SUBMISSION_WINDOW_CLOSED")
                attempts = await uow.submissions.find(
                    assignment_id=assignment.id, student_id=self.user.user_id
                )
                if len(attempts) >= assignment.submit_limit:
                    raise DomainError(409, "SUBMISSION_LIMIT_REACHED")
                row = e.Submission(
                    **data,
                    student_id=self.user.user_id,
                    attempt_no=max(
                        (r.attempt_no for r in attempts), default=0) + 1,
                )
                run = e.CheckRun(submission_id=row.id)
                await uow.submissions.add(row)
                await uow.checks.add(run)
                await self.queue(
                    uow,
                    row.id,
                    "CodeCheckRequested",
                    {
                        "run_id": run.id,
                        "submission_id": row.id,
                        "assignment_id": assignment.id,
                        "repository_url": row.repository_url,
                        "materials_url": assignment.materials_url,
                    },
                )
                return row

            return await self.create_once(uow, key, "/api/v1/submissions", data, create)

    async def get(self, submission_id):
        async with self.transaction() as uow:
            row, _, _ = await self.submission(uow, submission_id)
            return row

    async def list(self, page, assignment_id=None, student_id=None):
        self.role(Role.ADMIN, Role.PROFESSOR, Role.STUDENT)
        async with self.transaction() as uow:
            if assignment_id:
                _, course = await self.assignment(uow, assignment_id)
                await self.view(uow, course)
            rows = []
            for row in await uow.submissions.find():
                if (assignment_id and row.assignment_id != assignment_id) or (
                    student_id and row.student_id != student_id
                ):
                    continue
                _, course = await self.assignment(uow, row.assignment_id)
                if self.manages(course) or (
                    row.student_id == self.user.user_id and await self.sees(uow, course)
                ):
                    rows.append(row)
            return paginate(rows, page, ("submitted_at",), default="submitted_at")

    async def artifacts(self, submission_id):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id)
            runs = await uow.checks.find(submission_id=submission_id)
            return {
                "submission_id": submission_id,
                "data": [
                    {"run_id": r.id, "artifacts_url": r.artifacts_url}
                    for r in sorted(runs, key=lambda r: (r.created_at, r.id))
                    if r.artifacts_url
                ],
            }

    async def snapshot(self, submission_id):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id)
            rows = await uow.snapshots.find(submission_id=submission_id)
            if not rows:
                raise DomainError(404, "SNAPSHOT_NOT_FOUND")
            return rows[0]
