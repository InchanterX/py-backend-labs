from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, HttpUrl, model_validator

from src.core.schemas.checks import SourceSnapshot
from src.core.schemas.common import BaseInputModel


class SnapshotEvent(SourceSnapshot):
    model_config = ConfigDict(extra="forbid")


class SimilarityEvent(BaseInputModel):
    event_id: UUID
    run_id: UUID
    occurred_at: AwareDatetime
    status: Literal["PROCESSING", "COMPLETED", "FAILED"]
    result: dict[str, Any] | None = None
    artifacts_url: HttpUrl | None = None

    @model_validator(mode="after")
    def completed_result(self):
        if self.status == "COMPLETED" and self.result is None:
            raise ValueError("COMPLETED requires result")
        return self


class CheckEvent(SimilarityEvent):
    snapshot: SnapshotEvent | None = None
