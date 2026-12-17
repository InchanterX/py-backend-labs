import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any
from uuid import UUID, uuid4

from src.core import entities as e
from src.core.context import request_id
from src.core.errors import DomainError
from src.core.identity import CurrentUser, Role
from src.core.ports import Repository, UnitOfWork, UnitOfWorkFactory


def get_service_info():
    return {"healthy": True}


def encode(value: Any) -> Any:
    if isinstance(value, e.Entity):
        value = asdict(value)
    return json.loads(json.dumps(value, default=str, sort_keys=True, allow_nan=False))


def paginate(rows, page, fields=(), default="created_at", identity="id"):
    order = page.sort or f"{default}:desc"
    parts = order.split(":")
    if (
        len(parts) != 2
        or parts[0] not in {"created_at", "updated_at", *fields}
        or parts[1] not in {"asc", "desc"}
    ):
        raise DomainError(422, "VALIDATION_ERROR",
                          "Invalid sort field or direction")
    field, direction = parts
    ordered = sorted(
        rows,
        key=lambda row: (getattr(row, field), getattr(row, identity)),
        reverse=direction == "desc",
    )
    return {
        "data": ordered[page.offset: page.offset + page.limit],
        "pagination": {"offset": page.offset, "limit": page.limit, "total": len(rows)},
    }


async def required[T: e.Entity](repo: Repository[T], entity_id: UUID, code: str) -> T:
    row = await repo.get(entity_id)
    if row is None:
        raise DomainError(404, code)
    return row


class Service:
    def __init__(self, factory: UnitOfWorkFactory, user: CurrentUser, timeout: float = 5):
        self.factory = factory
        self.user = user
        self.timeout = timeout

    @asynccontextmanager
    async def transaction(self):
        uow = self.factory()
        try:
            await asyncio.wait_for(uow.__aenter__(), timeout=self.timeout)
        except TimeoutError as exc:
            raise DomainError(
                409, "IDEMPOTENCY_IN_PROGRESS", "Transaction is busy; retry later"
            ) from exc
        try:
            yield uow
            await uow.commit()
        except BaseException as exc:
            await uow.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            await uow.__aexit__(None, None, None)

    def role(self, *roles: Role) -> None:
        if not self.user.roles.intersection(roles):
            raise DomainError(403, "FORBIDDEN_ROLE")

    def manages(self, course: e.Course) -> bool:
        return Role.ADMIN in self.user.roles or (
            Role.PROFESSOR in self.user.roles and course.teacher_id == self.user.user_id
        )

    def manage(self, course: e.Course) -> None:
        if not self.manages(course):
            raise DomainError(403, "FORBIDDEN_NOT_COURSE_MEMBER")

    async def sees(self, uow: UnitOfWork, course: e.Course) -> bool:
        return self.manages(course) or (
            Role.STUDENT in self.user.roles
            and course.status != "DRAFT"
            and bool(await uow.enrollments.find(course_id=course.id, student_id=self.user.user_id))
        )

    async def view(self, uow: UnitOfWork, course: e.Course) -> None:
        if not await self.sees(uow, course):
            raise DomainError(403, "FORBIDDEN_NOT_COURSE_MEMBER")

    async def assignment(self, uow: UnitOfWork, assignment_id: UUID):
        assignment = await required(uow.assignments, assignment_id, "ASSIGNMENT_NOT_FOUND")
        course = await required(uow.courses, assignment.course_id, "COURSE_NOT_FOUND")
        return assignment, course

    async def submission(self, uow: UnitOfWork, submission_id: UUID, manage=False):
        submission = await required(uow.submissions, submission_id, "SUBMISSION_NOT_FOUND")
        assignment, course = await self.assignment(uow, submission.assignment_id)
        if manage:
            self.manage(course)
        elif not self.manages(course):
            await self.view(uow, course)
            if submission.student_id != self.user.user_id:
                raise DomainError(403, "FORBIDDEN_NOT_OWNER")
        return submission, assignment, course

    async def create_once(
        self,
        uow: UnitOfWork,
        key: UUID,
        path: str,
        body: dict,
        create: Callable[[], Awaitable[Any]],
    ):
        digest = hashlib.sha256(
            json.dumps(encode(body), sort_keys=True,
                       separators=(",", ":")).encode()
        ).hexdigest()
        matches = await uow.idempotency.find(
            actor_id=self.user.user_id, method="POST", path=path, key=key
        )
        if matches:
            if matches[0].request_hash != digest:
                raise DomainError(409, "IDEMPOTENCY_CONFLICT")
            return matches[0].response_body
        result = encode(await create())
        await uow.idempotency.add(
            e.IdempotencyRecord(
                actor_id=self.user.user_id,
                method="POST",
                path=path,
                key=key,
                request_hash=digest,
                response_status=201,
                response_body=result,
            )
        )
        return result

    async def queue(self, uow: UnitOfWork, aggregate_id: UUID, event_type: str, payload: dict):
        message = e.OutboxMessage(
            aggregate_id=aggregate_id, event_type=event_type, payload={})
        message.payload = encode(
            {
                "event_id": message.id,
                "event_type": event_type,
                "schema_version": 1,
                "occurred_at": message.created_at,
                "request_id": request_id.get() or uuid4(),
                "aggregate_id": aggregate_id,
                "payload": payload,
            }
        )
        await uow.outbox.add(message)
