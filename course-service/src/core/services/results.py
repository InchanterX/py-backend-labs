"""Transactional result application shared by polling and signed webhooks."""

from src.core import entities as e
from src.core.errors import DomainError
from src.core.services.common import required


async def apply_check_result(uow, run_id, data, invalid_status=502):
    run = await required(uow.checks, run_id, "RUN_NOT_FOUND")
    submission = await required(uow.submissions, run.submission_id, "SUBMISSION_NOT_FOUND")
    assignment = await required(uow.assignments, submission.assignment_id, "ASSIGNMENT_NOT_FOUND")
    await required(uow.courses, assignment.course_id, "COURSE_NOT_FOUND", for_update=True)
    await required(uow.assignments, assignment.id, "ASSIGNMENT_NOT_FOUND", for_update=True)
    submission = await required(
        uow.submissions, submission.id, "SUBMISSION_NOT_FOUND", for_update=True
    )
    run = await required(uow.checks, run_id, "RUN_NOT_FOUND", for_update=True)
    status = data.get("status")
    if status not in {"PROCESSING", "COMPLETED", "FAILED"}:
        raise DomainError(
            invalid_status,
            "INVALID_RESULT" if invalid_status == 422 else "UPSTREAM_INVALID_RESPONSE",
        )
    terminal = run.status in {"COMPLETED", "FAILED"}
    if terminal and status == "PROCESSING":
        return run
    snapshots = await uow.snapshots.find(submission_id=submission.id)
    snapshot = snapshots[0] if snapshots else None
    incoming = data.get("snapshot")
    if incoming:
        if incoming["submission_id"] != submission.id:
            raise DomainError(
                invalid_status,
                "INVALID_RESULT" if invalid_status == 422 else "UPSTREAM_INVALID_RESPONSE",
            )
        if snapshot and any(getattr(snapshot, k) != v for k, v in incoming.items()):
            raise DomainError(409, "EVENT_CONFLICT", "Snapshot is immutable")
        if not snapshot:
            if terminal:
                raise DomainError(409, "EVENT_CONFLICT")
            snapshot = e.SourceSnapshot(**incoming)
            await uow.snapshots.add(snapshot)
    if terminal:
        if (
            status != run.status
            or data.get("result") != run.result
            or data.get("artifacts_url") != run.artifacts_url
        ):
            raise DomainError(409, "EVENT_CONFLICT")
        return run
    if status == "COMPLETED" and (snapshot is None or not isinstance(data.get("result"), dict)):
        raise DomainError(
            invalid_status,
            "INVALID_RESULT" if invalid_status == 422 else "UPSTREAM_INVALID_RESPONSE",
        )
    run.snapshot_id = snapshot.id if snapshot else None
    run.status = status
    run.result = data.get("result")
    run.artifacts_url = data.get("artifacts_url")
    run.updated_at = e.utcnow()
    await uow.checks.save(run)
    latest = max(
        await uow.checks.find(submission_id=submission.id),
        key=lambda r: (r.created_at, r.id),
    )
    if latest.id == run.id:
        submission.status = status
        submission.updated_at = e.utcnow()
        await uow.submissions.save(submission)
    return run


async def apply_similarity_result(uow, run_id, data):
    run = await required(uow.similarities, run_id, "RUN_NOT_FOUND", for_update=True)
    status = data["status"]
    if run.status in {"COMPLETED", "FAILED"}:
        if status == "PROCESSING":
            return run
        if (
            status != run.status
            or data.get("result") != run.result
            or data.get("artifacts_url") != run.artifacts_url
        ):
            raise DomainError(409, "EVENT_CONFLICT")
        return run
    run.status = status
    run.result = data.get("result")
    run.artifacts_url = data.get("artifacts_url")
    run.updated_at = e.utcnow()
    await uow.similarities.save(run)
    return run
