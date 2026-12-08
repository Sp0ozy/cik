from datetime import UTC, datetime
from itertools import count

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.config import RIGA
from cik.data.db import transaction
from cik.data.models import AppUser, Category, Entry, EntryChange, RawMessage, UserKeyword
from cik.telegram.dialog import Incoming, handle

SM = async_sessionmaker[AsyncSession]
A, B = 111, 222
_ids = count(1)


async def say(sm: SM, tg_id: int, text: str | None = None, data: str | None = None) -> str:
    uid = next(_ids)
    inc = Incoming(uid, tg_id, tg_id, datetime.now(UTC), message_id=uid, text=text, data=data)
    return (await handle(sm, inc))[0].text


async def stored(sm: SM, tg_id: int) -> tuple[list[int], datetime | None]:
    async with transaction(sm) as s:
        user = (
            await s.execute(select(AppUser).where(AppUser.telegram_user_id == tg_id))
        ).scalar_one()
        counts = [
            select(func.count()).select_from(Entry).where(Entry.user_id == user.id),
            select(func.count()).select_from(EntryChange).where(EntryChange.user_id == user.id),
            select(func.count())
            .select_from(RawMessage)
            .join(Entry, Entry.id == RawMessage.entry_id)
            .where(Entry.user_id == user.id),
            select(func.count()).select_from(Category).where(Category.user_id == user.id),
            select(func.count(func.distinct(UserKeyword.word))).where(
                UserKeyword.user_id == user.id
            ),
        ]
        return [(await s.execute(c)).scalar_one() for c in counts], user.model_consent_at


async def test_my_data_matches_the_database(sm: SM) -> None:
    for tg_id in (A, B):
        await say(sm, tg_id, "/start")
        await say(sm, tg_id, "madamei 15")
        await say(sm, tg_id, "suņu frizieris")
    for text in ["kafija 3,50", "/labot 2 3", "/limits 600"]:
        await say(sm, A, text)
    await say(sm, A, data="consent:yes")

    reply = await say(sm, A, "/mani_dati")

    (entries, changes, raw, own, words), consent_at = await stored(sm, A)
    assert (entries, changes, raw, own) == (2, 2, 1, 1) and words > 0
    assert consent_at is not None
    day = consent_at.astimezone(RIGA).strftime("%d.%m.%Y")
    for line in [
        f"Ieraksti: {entries}",
        f"Ierakstu labojumi un dzēšanas: {changes}",
        f"Saglabātie ziņu teksti: {raw}",
        f"Tavas kategorijas: {own}",
        f"Iemācītie vārdi: {words}",
        "Mēneša limits: 600,00 EUR",
        f"Google Gemini atļauja: jā (izvēlēts {day})",
    ]:
        assert line in reply.splitlines()


async def test_word_learned_for_both_kinds_counts_once(sm: SM) -> None:
    await say(sm, A, "/start")
    async with transaction(sm) as s:
        uid = (
            await s.execute(select(AppUser.id).where(AppUser.telegram_user_id == A))
        ).scalar_one()
        for kind in ("expense", "income"):
            cat = (
                (
                    await s.execute(
                        select(Category.id).where(Category.kind == kind, Category.user_id.is_(None))
                    )
                )
                .scalars()
                .first()
            )
            s.add(UserKeyword(user_id=uid, kind=kind, word="acme", category_id=cat))
    assert "Iemācītie vārdi: 1" in (await say(sm, A, "/mani_dati")).splitlines()


async def test_my_data_of_a_new_user(sm: SM) -> None:
    await say(sm, A, "/start")
    await say(sm, B, "/start")
    await say(sm, B, "kafija 3,50")
    reply = await say(sm, A, "/mani_dati")
    assert "Ieraksti: 0" in reply.splitlines()
    assert "Mēneša limits: nav" in reply.splitlines()
    assert "Google Gemini atļauja: vēl nav izvēlēts" in reply.splitlines()
    assert "24 mēnešus" in reply and "30 dienas" in reply and "/dzest_visu" in reply
