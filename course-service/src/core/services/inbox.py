"""Deduplication and state changes share a single PostgreSQL transaction."""

from src.core.entities import InboxMessage
from src.core.errors import DomainError
from src.core.services.results import apply_check_result, apply_similarity_result
from src.core.transactions import transaction


class InboxService:
    def __init__(self, factory, timeout=5):
        self.factory = factory
        self.timeout = timeout

    async def handle(self, kind, event_id, run_id, data, payload_hash):
        async with transaction(self.factory, self.timeout) as uow:
            await uow.lock(f"inbox:{event_id}")
            existing = await uow.inbox.get(event_id)
            if existing:
                if existing.payload_hash != payload_hash:
                    raise DomainError(409, "EVENT_CONFLICT")
                return
            if kind == "check":
                await apply_check_result(uow, run_id, data, invalid_status=422)
            elif kind == "similarity":
                await apply_similarity_result(uow, run_id, data)
            else:
                raise ValueError("Unknown event source")
            await uow.inbox.add(InboxMessage(id=event_id, payload_hash=payload_hash))
