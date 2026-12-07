from datetime import UTC, datetime
from itertools import count

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.data.db import transaction
from cik.data.models import AppUser, Entry, EntryChange, RawMessage, SpendingLimit
from cik.telegram import texts
from cik.telegram.dialog import Incoming, handle

SM = async_sessionmaker[AsyncSession]
A, B = 111, 222
_ids = count(1)


def msg(tg_id: int, text: str) -> Incoming:
    uid = next(_ids)
    return Incoming(uid, tg_id, tg_id, datetime.now(UTC), message_id=uid, text=text)


async def say(sm: SM, tg_id: int, text: str) -> str:
    return (await handle(sm, msg(tg_id, text)))[0].text


async def fill(sm: SM, tg_id: int) -> None:
    for text in ["/start", "/limits 600", "kafija 3,50", "dāvana 15", "/labot 1 3"]:
        await say(sm, tg_id, text)


async def rows(sm: SM, tg_id: int) -> list[int]:
    async with transaction(sm) as s:
        user = select(AppUser.id).where(AppUser.telegram_user_id == tg_id).scalar_subquery()
        counts = [
            select(func.count()).select_from(AppUser).where(AppUser.id == user),
            select(func.count()).select_from(Entry).where(Entry.user_id == user),
            select(func.count()).select_from(EntryChange).where(EntryChange.user_id == user),
            select(func.count()).select_from(SpendingLimit).where(SpendingLimit.user_id == user),
            select(func.count())
            .select_from(RawMessage)
            .join(Entry, Entry.id == RawMessage.entry_id)
            .where(Entry.user_id == user),
        ]
        return [(await s.execute(c)).scalar_one() for c in counts]


@pytest.mark.parametrize("word", ["DZĒST", "dzēst", "Dzest"])
async def test_confirmed_deletion_removes_only_that_user(sm: SM, word: str) -> None:
    await fill(sm, A)
    await fill(sm, B)
    before = await rows(sm, B)
    assert before == [1, 2, 1, 1, 1]

    assert await say(sm, A, "/dzest_visu") == texts.CONFIRM_ACCOUNT_DELETE
    assert await say(sm, A, word) == texts.ACCOUNT_DELETED

    async with transaction(sm) as s:
        assert (await s.execute(select(func.count()).select_from(RawMessage))).scalar_one() == 1
    assert await rows(sm, A) == [0, 0, 0, 0, 0]
    assert await rows(sm, B) == before
    assert "Vispirms nospied /start" in await say(sm, A, "kafija 3")
    assert "Vispirms nospied /start" in await say(sm, A, "/dzest_visu")


@pytest.mark.parametrize("stale", ["del:1", "delok:1", "edit:1", "cat:1:izklaide"])
async def test_stale_button_after_reregistering_hits_nothing(sm: SM, stale: str) -> None:
    await say(sm, A, "/start")
    old = (await handle(sm, msg(A, "dāvana 5")))[0]
    assert ("Atstāt „Cits”", "keep:1") in old.buttons[-1]
    await say(sm, A, "/dzest_visu")
    await say(sm, A, "DZĒST")
    await say(sm, A, "/start")
    new = (await handle(sm, msg(A, "kafija 3,50")))[0]
    assert new.buttons == [[("Labot", "edit:2"), ("Dzēst", "del:2")]]

    press = Incoming(next(_ids), A, A, datetime.now(UTC), data=stale)
    [reply] = await handle(sm, press)
    assert reply.text.startswith("<b>Kļūda:</b> Ieraksts ar šādu numuru nav atrasts")
    listing = await say(sm, A, "/ieraksti")
    assert "#1 Izdevums −3,50 EUR" in listing and "Kafija" in listing


@pytest.mark.parametrize("reply", ["nē", "DZĒST VISU", "/help", "kafija 3"])
async def test_any_other_reply_cancels(sm: SM, reply: str) -> None:
    await fill(sm, A)
    await say(sm, A, "/dzest_visu")
    assert await say(sm, A, reply) == texts.ACCOUNT_DELETE_CANCELLED
    assert await rows(sm, A) == [1, 2, 1, 1, 1]
    assert "DZĒST" not in await say(sm, A, "DZĒST")
