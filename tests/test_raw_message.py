from helpers import add, user
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction
from cik.data.models import Entry, RawMessage

SM = async_sessionmaker[AsyncSession]


class FakeModel:
    async def generate(self, text: str, instruction: str, allowed: list[str]) -> str:
        return '{"category": "izklaide"}'


async def raw_texts(sm: SM) -> dict[int, str]:
    async with transaction(sm) as s:
        stmt = select(Entry.entry_no, RawMessage.text).join(Entry, Entry.id == RawMessage.entry_id)
        return {no: text for no, text in (await s.execute(stmt)).all()}


async def test_text_is_kept_only_without_a_parser_category(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "kafija 3,50")
    await add(sm, uid, "alga 900")
    await add(sm, uid, "madamei 15")
    async with transaction(sm) as s:
        await service.set_model_consent(s, uid, True)
    await add(sm, uid, "boulings 12", model=FakeModel())
    assert await raw_texts(sm) == {3: "madamei 15", 4: "boulings 12"}


async def test_deleting_the_entry_deletes_its_text(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "madamei 15")
    async with transaction(sm) as s:
        await service.delete_entry(s, uid, 1)
    assert await raw_texts(sm) == {}
