from helpers import add, user
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction

SM = async_sessionmaker[AsyncSession]


async def test_same_source_message_id_creates_one_entry(sm: SM) -> None:
    uid = await user(sm, 100)
    first = await add(sm, uid, "kafija 3,50", message_id=77)
    second = await add(sm, uid, "kafija 3,50", message_id=77)
    assert not first.duplicate and second.duplicate
    assert second.entry == first.entry
    async with transaction(sm) as s:
        entries, total = await service.list_entries(s, uid)
    assert total == 1 and entries[0].entry_no == 1


async def test_update_id_is_processed_once(sm: SM) -> None:
    async with transaction(sm) as s:
        assert await service.claim_update(s, 5001)
    async with transaction(sm) as s:
        assert not await service.claim_update(s, 5001)


async def test_register_is_idempotent(sm: SM) -> None:
    assert await user(sm, 100) == await user(sm, 100)
