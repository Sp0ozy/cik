from datetime import date
from decimal import Decimal

import pytest
from helpers import add, user
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction
from cik.errors import CikError

SM = async_sessionmaker[AsyncSession]


async def test_user_b_cannot_see_edit_or_delete_user_a_entry(sm: SM) -> None:
    a = await user(sm, 1001)
    b = await user(sm, 1002)
    await add(sm, a, "kafija 3,50")

    attempts = [
        lambda s: service.get_entry(s, b, 1),
        lambda s: service.edit_entry(s, b, 1, amount=Decimal("1")),
        lambda s: service.set_category(s, b, 1, "transports"),
        lambda s: service.delete_entry(s, b, 1),
        lambda s: service.delete_entry(s, b, "last"),
    ]
    for attempt in attempts:
        with pytest.raises(CikError) as e:
            async with transaction(sm) as s:
                await attempt(s)
        assert (e.value.code, e.value.status) == ("ENTRY_NOT_FOUND", 404)

    async with transaction(sm) as s:
        assert await service.list_entries(s, b) == ([], 0)
        assert await service.get_summary(s, b, date(2026, 12, 1)) is None
        entry = await service.get_entry(s, a, 1)
    assert entry.amount == Decimal("3.50")


async def test_same_entry_number_belongs_to_each_user(sm: SM) -> None:
    a = await user(sm, 1001)
    b = await user(sm, 1002)
    await add(sm, a, "kafija 3,50")
    await add(sm, b, "kafija 9")
    async with transaction(sm) as s:
        await service.edit_entry(s, b, 1, amount=Decimal("1"))
    async with transaction(sm) as s:
        assert (await service.get_entry(s, a, 1)).amount == Decimal("3.50")
        assert (await service.get_entry(s, b, 1)).amount == Decimal("1.00")


async def test_unregistered_user_is_403(sm: SM) -> None:
    with pytest.raises(CikError) as e:
        async with transaction(sm) as s:
            await service.get_user_id(s, 424242)
    assert (e.value.code, e.value.status) == ("USER_NOT_REGISTERED", 403)
