"""Conversions between database rows and detached domain entities."""

from dataclasses import fields

from src.core import entities as e
from src.infrastructure.postgres import models as m

MAPPING = {
    name: (getattr(m, cls), getattr(e, cls))
    for name, cls in {
        "courses": "Course",
        "enrollments": "Enrollment",
        "assignments": "Assignment",
        "submissions": "Submission",
        "snapshots": "SourceSnapshot",
        "checks": "CheckRun",
        "similarities": "SimilarityRun",
        "reviews": "Review",
        "outbox": "OutboxMessage",
        "inbox": "InboxMessage",
        "idempotency": "IdempotencyRecord",
    }.items()
}


def domain(row, entity):
    values = {f.name: getattr(row, f.name) for f in fields(entity) if f.name != "snapshot_ids"}
    if entity is e.SimilarityRun:
        values["snapshot_ids"] = tuple(link.snapshot_id for link in row.snapshot_links)
    return entity(**values)
