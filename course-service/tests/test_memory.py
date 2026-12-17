import asyncio
from uuid import uuid4

import pytest

from src.core.entities import Course, OutboxMessage
from src.core.ports import StorageConflictError, UnitOfWork
from src.infrastructure.memory import MemoryStore, MemoryUnitOfWork


def course():
    return Course(teacher_id=uuid4(), title="Python backend course")


async def test_atomic_commit_rollback_and_detached_records():
    store = MemoryStore()
    record = course()
    message = OutboxMessage(aggregate_id=record.id, event_type="Created", payload={"x": [1]})
    uow: UnitOfWork = MemoryUnitOfWork(store)
    async with uow:
        await uow.courses.add(record)
        await uow.outbox.add(message)
        await uow.commit()
    record.title = "external mutation"
    async with MemoryUnitOfWork(store) as transaction:
        stored = await transaction.courses.get(record.id)
        assert stored.title == "Python backend course"
        stored.title = "uncommitted mutation"
        assert (await transaction.courses.get(record.id)).title != stored.title
        assert len(await transaction.outbox.find(event_type="Created")) == 1
    with pytest.raises(ValueError):
        async with MemoryUnitOfWork(store) as transaction:
            stored.title = "rolled back"
            await transaction.courses.save(stored)
            await transaction.outbox.remove(message.id)
            raise ValueError("failure")
    async with MemoryUnitOfWork(store) as transaction:
        assert (await transaction.courses.get(record.id)).title == "Python backend course"
        assert await transaction.outbox.get(message.id) is not None
        with pytest.raises(StorageConflictError):
            await transaction.courses.add(record)
        with pytest.raises(KeyError):
            await transaction.courses.save(course())
        await transaction.courses.remove(record.id)
        await transaction.rollback()
        assert await transaction.courses.get(record.id) is not None


async def test_no_implicit_commit_and_inactive_access():
    store = MemoryStore()
    uow = MemoryUnitOfWork(store)
    record = course()
    async with uow:
        await uow.courses.add(record)
        with pytest.raises(RuntimeError):
            await uow.__aenter__()
    with pytest.raises(RuntimeError):
        await uow.courses.get(record.id)
    async with MemoryUnitOfWork(store) as transaction:
        assert await transaction.courses.get(record.id) is None
    async with MemoryUnitOfWork(MemoryStore()) as isolated:
        assert await isolated.courses.find() == []


async def test_concurrent_transactions_and_cancelled_waiter():
    store = MemoryStore()
    record = course()
    async with MemoryUnitOfWork(store) as transaction:
        await transaction.courses.add(record)
        await transaction.commit()

    async def append_title():
        async with MemoryUnitOfWork(store) as transaction:
            row = await transaction.courses.get(record.id)
            await asyncio.sleep(0)
            row.title += "!"
            await transaction.courses.save(row)
            await transaction.commit()

    await asyncio.gather(append_title(), append_title())
    async with MemoryUnitOfWork(store) as transaction:
        assert (await transaction.courses.get(record.id)).title.endswith("!!")
        waiter = asyncio.create_task(append_title())
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
    await asyncio.wait_for(append_title(), timeout=1)


def test_uow_dependency_and_app_isolation(settings):
    from typing import Annotated

    from fastapi import Depends
    from fastapi.testclient import TestClient

    from src.web.app import create_app
    from src.web.dependencies import get_uow
    from src.web.lifespans import lifespan_app

    first = create_app(settings, (), lifespan=lifespan_app)
    second = create_app(settings, (), lifespan=lifespan_app)

    @first.post("/test-course")
    async def create(uow: Annotated[UnitOfWork, Depends(get_uow)]):
        async with uow:
            await uow.courses.add(course())
            await uow.commit()
            return len(await uow.courses.find())

    with TestClient(first) as client, TestClient(second):
        assert client.post("/test-course").json() == 1
        assert client.post("/test-course").json() == 2
        assert first.state.uow_factory().store is not second.state.uow_factory().store
