import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from src.core.errors import DomainError
from src.core.ports import UnitOfWork, UnitOfWorkFactory


@asynccontextmanager
async def transaction(factory: UnitOfWorkFactory, timeout: float = 5) -> AsyncIterator[UnitOfWork]:
    uow = factory()
    try:
        async with asyncio.timeout(timeout):
            await uow.__aenter__()  # pylint: disable=unnecessary-dunder-call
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
    await uow.__aexit__(None, None, None)
