# SQLAlchemy func builds callable SQL expressions dynamically.
# pylint: disable=not-callable
"""SQL-side visibility, counts, ordering and pagination; no per-row queries."""

from uuid import UUID

from sqlalchemy import and_, exists, func, literal, or_, select

from src.core.identity import Role
from src.infrastructure.postgres import models as m
from src.infrastructure.postgres.mapping import MAPPING, domain


class PageReader:
    def __init__(self, uow):
        self.uow = uow

    async def course_list_revision(self) -> UUID:
        return (await self.uow.execute(select(m.CourseListRevision.version))).scalar_one()

    async def fetch(self, resource, user, offset, limit, field, descending, filters):
        model, entity = MAPPING[resource]
        statement = select(model)
        if resource == "courses":
            course = m.Course
        elif resource in {"assignments", "enrollments"}:
            statement = statement.join(
                m.Course, model.course_id == m.Course.id)
            course = m.Course
        elif resource == "similarities":
            statement = statement.join(m.Assignment, model.assignment_id == m.Assignment.id).join(
                m.Course
            )
            course = m.Course
        else:
            if resource in {"checks", "reviews"}:
                statement = statement.join(
                    m.Submission, model.submission_id == m.Submission.id)
            statement = statement.join(
                m.Assignment, m.Submission.assignment_id == m.Assignment.id
            ).join(m.Course)
            course = m.Course
        manageable = or_(
            literal(Role.ADMIN in user.roles),
            and_(literal(Role.PROFESSOR in user.roles),
                 course.teacher_id == user.user_id),
        )
        membership = (
            exists()
            .where(m.Enrollment.course_id == course.id, m.Enrollment.student_id == user.user_id)
            .correlate(course)
        )
        student = and_(
            literal(Role.STUDENT in user.roles), course.status.in_(
                ["ACTIVE", "CLOSED"]), membership
        )
        if resource in {"submissions", "checks", "reviews"}:
            student = and_(student, m.Submission.student_id == user.user_id)
        visible = (
            manageable if resource in {
                "enrollments", "similarities"} else or_(manageable, student)
        )
        statement = statement.where(visible)
        for name, value in filters.items():
            if value is not None:
                statement = statement.where(getattr(model, name) == value)
        total = (
            await self.uow.execute(select(func.count()).select_from(statement.subquery()))
        ).scalar_one()
        column = getattr(model, field)
        identity = model.student_id if resource == "enrollments" else model.id
        order = [column.desc(), identity.desc()] if descending else [
            column.asc(), identity.asc()]
        rows = (
            (await self.uow.execute(statement.order_by(*order).offset(offset).limit(limit)))
            .scalars()
            .all()
        )
        return {
            "data": [domain(row, entity) for row in rows],
            "pagination": {"offset": offset, "limit": limit, "total": total},
        }
