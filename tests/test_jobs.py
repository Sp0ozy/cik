from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from helpers import NOW, add, user
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.config import RIGA
from cik.data.db import transaction
from cik.data.models import Entry, EntryChange, ProcessedUpdate, RawMessage
from cik.telegram import jobs, texts

SM = async_sessionmaker[AsyncSession]
SECOND = timedelta(seconds=1)


def riga(*args: int) -> datetime:
    return datetime(*args, tzinfo=RIGA)


@pytest.mark.parametrize(
    ("now", "due", "job"),
    [
        (riga(2026, 12, 7, 2, 0), riga(2026, 12, 7, 3, 0), "retention"),  # Monday
        (riga(2026, 12, 7, 3, 0), riga(2026, 12, 7, 9, 0), "weekly"),
        (riga(2026, 12, 7, 9, 0), riga(2026, 12, 8, 3, 0), "retention"),
        (riga(2026, 12, 13, 23, 0), riga(2026, 12, 14, 3, 0), "retention"),  # Sunday
        # 28 March 2027 03:00 does not exist in Riga: clocks jump to 04:00 EEST
        (riga(2027, 3, 27, 12, 0), datetime(2027, 3, 28, 1, 0, tzinfo=UTC), "retention"),
        (riga(2027, 3, 29, 5, 0), datetime(2027, 3, 29, 6, 0, tzinfo=UTC), "weekly"),
        (riga(2027, 10, 30, 12, 0), datetime(2027, 10, 31, 0, 0, tzinfo=UTC), "retention"),
    ],
)
def test_next_run(now: datetime, due: datetime, job: str) -> None:
    assert service.next_run(now) == (due.astimezone(UTC), job)
    assert service.next_run(now.astimezone(UTC)) == (due.astimezone(UTC), job)


async def count(sm: SM, model: type) -> int:
    async with transaction(sm) as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def test_retention_boundaries(sm: SM) -> None:
    uid = await user(sm, 100)
    two_years = riga(2024, 12, 7, 12, 0)
    await add(sm, uid, "dāvana 1", at=two_years - SECOND)  # 1: deleted with its raw text
    await add(sm, uid, "dāvana 2", at=two_years)  # 2: kept
    await add(sm, uid, "dāvana 3")  # 3: raw text 30 days old
    await add(sm, uid, "dāvana 4")  # 4: raw text 30 days and a second old
    async with transaction(sm) as s:
        await service.edit_entry(s, uid, 2, amount=Decimal("5"))
        await service.edit_entry(s, uid, 3, amount=Decimal("5"))
        changes = (await s.execute(select(EntryChange.id).order_by(EntryChange.id))).scalars()
        old_change, new_change = list(changes)
        stmt = update(EntryChange).where(EntryChange.id == old_change)
        await s.execute(stmt.values(changed_at=two_years - SECOND))
        await s.execute(
            update(EntryChange).where(EntryChange.id == new_change).values(changed_at=two_years)
        )
        for entry_no, stored in [(3, NOW - timedelta(30)), (4, NOW - timedelta(30) - SECOND)]:
            entry_id = select(Entry.id).where(Entry.user_id == uid, Entry.entry_no == entry_no)
            stmt = update(RawMessage).where(RawMessage.entry_id == entry_id.scalar_subquery())
            await s.execute(stmt.values(stored_at=stored))
        s.add(ProcessedUpdate(update_id=1, received_at=NOW - timedelta(7)))
        s.add(ProcessedUpdate(update_id=2, received_at=NOW - timedelta(7) - SECOND))

    await jobs.run_retention(sm, NOW)

    async with transaction(sm) as s:
        entries = set((await s.execute(select(Entry.entry_no))).scalars())
        raw = set((await s.execute(select(Entry.entry_no).join(RawMessage))).scalars())
        updates = set((await s.execute(select(ProcessedUpdate.update_id))).scalars())
        changes_left = list((await s.execute(select(EntryChange.id))).scalars())
    assert entries == {2, 3, 4}
    assert raw == {2, 3}
    assert changes_left == [new_change]
    assert updates == {1}


async def test_weekly_summary_window_in_riga_time_across_dst(sm: SM) -> None:
    monday = riga(2027, 3, 29, 9, 0)  # the week before had the switch to summer time
    inside, outside, other, _ = [await user(sm, n) for n in (1, 2, 3, 4)]
    await add(sm, inside, "kafija 2", at=riga(2027, 3, 22, 0, 0))
    await add(sm, inside, "veikals 10", at=riga(2027, 3, 28, 23, 59))
    await add(sm, inside, "alga 100", at=riga(2027, 3, 25, 12, 0))
    await add(sm, inside, "kino 4", at=riga(2027, 3, 24, 12, 0))
    await add(sm, inside, "aptieka 1", at=riga(2027, 3, 23, 12, 0))
    await add(sm, outside, "kafija 2", at=riga(2027, 3, 21, 23, 59))
    await add(sm, outside, "kafija 2", at=riga(2027, 3, 29, 0, 30))  # 21:30 UTC Sunday
    await add(sm, other, "kafija 7", at=riga(2027, 3, 28, 23, 30))

    start, end = service.last_week(monday)
    assert (start, end) == (riga(2027, 3, 22, 0, 0), riga(2027, 3, 29, 0, 0))
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(days=7, hours=-1)

    async with transaction(sm) as s:
        result = dict(await service.weekly_summaries(s, monday))
    assert set(result) == {1, 3}
    week = result[1]
    assert (week.income, week.expense, week.difference) == (
        Decimal("100.00"),
        Decimal("17.00"),
        Decimal("83.00"),
    )
    assert texts.weekly(week).count("EUR") == 3 + 3  # three totals, top three categories


async def test_weekly_send_failure_does_not_stop_others(sm: SM) -> None:
    for tg in (1, 2, 3):
        await add(sm, await user(sm, tg), "kafija 2", at=NOW - timedelta(days=7))
    sent: list[int] = []

    async def send(chat_id: int, text: str) -> None:
        if chat_id == 2:
            raise ConnectionError("blocked")
        sent.append(chat_id)

    assert await jobs.run_weekly(sm, NOW, send) == 2
    assert sent == [1, 3]
