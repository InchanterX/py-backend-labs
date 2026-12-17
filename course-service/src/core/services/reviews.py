from src.core import entities as e
from src.core.errors import DomainError
from src.core.services.common import Service, query_page, required


class ReviewsService(Service):
    async def create(self, submission_id, data, key):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id, manage=True)

            async def create():
                if not await uow.checks.find(submission_id=submission_id, status="COMPLETED"):
                    raise DomainError(409, "INVALID_STATE",
                                      "A completed check is required")
                row = e.Review(submission_id=submission_id,
                               author_id=self.user.user_id, **data)
                await uow.reviews.add(row)
                return row

            return await self.create_once(
                uow, key, f"/api/v1/submissions/{submission_id}/review", data, create
            )

    async def list(self, submission_id, page):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id)
            return await query_page(uow, "reviews", self.user, page, submission_id=submission_id)

    async def get(self, submission_id, review_id):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id)
            row = await required(uow.reviews, review_id, "REVIEW_NOT_FOUND")
            if row.submission_id != submission_id:
                raise DomainError(404, "REVIEW_NOT_FOUND")
            return row

    async def update(self, submission_id, review_id, data):
        async with self.transaction() as uow:
            await self.submission(uow, submission_id, manage=True)
            row = await required(uow.reviews, review_id, "REVIEW_NOT_FOUND")
            if row.submission_id != submission_id:
                raise DomainError(404, "REVIEW_NOT_FOUND")
            latest = max(
                await uow.reviews.find(submission_id=submission_id),
                key=lambda r: (r.created_at, r.id),
            )
            if latest.id != row.id:
                raise DomainError(409, "INVALID_STATE",
                                  "Only the current review can be edited")
            for k, v in data.items():
                setattr(row, k, v)
            row.updated_at = e.utcnow()
            await uow.reviews.save(row)
            return row
