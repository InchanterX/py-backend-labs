from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, Field

from src.core.schemas.common import BaseInputModel, BaseSchemaModel, Pagination, PatchModel

Mark = Annotated[float, Field(ge=10, le=100, allow_inf_nan=False)]


class Review(BaseSchemaModel):
    id: UUID
    submission_id: UUID
    author_id: UUID
    feedback: str
    mark: Mark
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ReviewCreate(BaseInputModel):
    feedback: str
    mark: Mark


class ReviewEdit(PatchModel):
    feedback: str | None = None
    mark: Mark | None = None


class Reviews(BaseSchemaModel):
    data: list[Review]
    pagination: Pagination
