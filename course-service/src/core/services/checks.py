from src.core import entities as e
from src.core.errors import DomainError
from src.core.ports import CheckResultClient
from src.core.services.common import Service, query_page, required
from src.core.services.results import apply_check_result


class ChecksService(Service):
    async def list(self, submission_id, page):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id)
            return await query_page(uow, "checks", self.user, page, submission_id=submission_id)

    async def retry(self, submission_id, key):
        async with self.transaction() as uow:
            submission, assignment, _ = await self.submission(uow, submission_id, manage=True)

            async def create():
                runs = await uow.checks.find(submission_id=submission_id)
                if any(r.status in {"PENDING", "PROCESSING"} for r in runs):
                    raise DomainError(409, "CHECK_ALREADY_RUNNING")
                snapshots = await uow.snapshots.find(submission_id=submission_id)
                snapshot = snapshots[0] if snapshots else None
                run = e.CheckRun(
                    submission_id=submission_id, snapshot_id=snapshot.id if snapshot else None
                )
                await uow.checks.add(run)
                submission.status = "SUBMITTED"
                submission.updated_at = e.utcnow()
                await uow.submissions.save(submission)
                await self.queue(
                    uow,
                    submission_id,
                    "CodeCheckRequested",
                    {
                        "run_id": run.id,
                        "submission_id": submission_id,
                        "assignment_id": assignment.id,
                        "repository_url": submission.repository_url,
                        "materials_url": assignment.materials_url,
                        "snapshot_id": snapshot.id if snapshot else None,
                        "storage_url": snapshot.storage_url if snapshot else None,
                    },
                )
                return run

            return await self.create_once(
                uow, key, f"/api/v1/submissions/{submission_id}/checks", {}, create
            )

    async def refresh(self, run_id, client: CheckResultClient):
        # Read/authorize, then perform network I/O without holding the transaction.
        async with self.transaction() as uow:
            run = await required(uow.checks, run_id, "RUN_NOT_FOUND")
            await self.submission(uow, run.submission_id, manage=True)
        result = await client.fetch_result(run_id)
        return await self.apply_result(run_id, result)

    async def apply_result(self, run_id, data):
        """Trusted application entry point; no unsigned public result endpoint."""
        async with self.transaction() as uow:
            run = await required(uow.checks, run_id, "RUN_NOT_FOUND")
            await self.submission(uow, run.submission_id, manage=True)
            return await apply_check_result(uow, run_id, data)
