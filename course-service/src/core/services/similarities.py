from src.core import entities as e
from src.core.errors import DomainError
from src.core.identity import Role
from src.core.services.common import Service, paginate, required


class SimilaritiesService(Service):
    async def create(self, data, key):
        async with self.transaction() as uow:
            _, course = await self.assignment(uow, data["assignment_id"])
            self.manage(course)

            async def create():
                ids = data["snapshot_ids"]
                if len(ids) < 2 or len(set(ids)) != len(ids):
                    raise DomainError(
                        422, "VALIDATION_ERROR", "At least two unique snapshots required"
                    )
                students = set()
                locations = []
                for snapshot_id in ids:
                    snapshot = await required(uow.snapshots, snapshot_id, "SNAPSHOT_NOT_FOUND")
                    submission = await required(
                        uow.submissions, snapshot.submission_id, "SUBMISSION_NOT_FOUND"
                    )
                    if (
                        submission.assignment_id != data["assignment_id"]
                        or submission.student_id in students
                    ):
                        raise DomainError(
                            409,
                            "INVALID_STATE",
                            "Snapshots must belong to one assignment and distinct students",
                        )
                    if not await uow.checks.find(
                        submission_id=submission.id, status="COMPLETED", snapshot_id=snapshot.id
                    ):
                        raise DomainError(409, "INVALID_STATE")
                    students.add(submission.student_id)
                    locations.append(snapshot.storage_url)
                row = e.SimilarityRun(
                    assignment_id=data["assignment_id"], snapshot_ids=tuple(ids))
                await uow.similarities.add(row)
                await self.queue(
                    uow,
                    row.id,
                    "SimilarityCheckRequested",
                    {
                        "run_id": row.id,
                        "assignment_id": row.assignment_id,
                        "snapshot_ids": ids,
                        "storage_urls": locations,
                    },
                )
                return row

            return await self.create_once(uow, key, "/api/v1/similarity-runs", data, create)

    async def get(self, run_id):
        async with self.transaction() as uow:
            row = await required(uow.similarities, run_id, "RUN_NOT_FOUND")
            _, course = await self.assignment(uow, row.assignment_id)
            self.manage(course)
            return row

    async def list(self, page, assignment_id=None):
        self.role(Role.ADMIN, Role.PROFESSOR)
        async with self.transaction() as uow:
            if assignment_id:
                _, course = await self.assignment(uow, assignment_id)
                self.manage(course)
            rows = []
            for row in await uow.similarities.find():
                _, course = await self.assignment(uow, row.assignment_id)
                if (assignment_id is None or row.assignment_id == assignment_id) and self.manages(
                    course
                ):
                    rows.append(row)
            return paginate(rows, page)
