import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from helpers import NOW, add, user
from sqlalchemy import select, update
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
def test_next_due(now: datetime, due: datetime, job: str) -> None:
    retention, weekly = service.next_retention(now), service.next_weekly(now)
    assert min(retention, weekly) == due.astimezone(UTC)
    assert (retention < weekly) == (job == "retention")
    utc = now.astimezone(UTC)
    assert (service.next_retention(utc), service.next_weekly(utc)) == (retention, weekly)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 12, 7, 12, 0, tzinfo=UTC), datetime(2024, 12, 7, 12, 0, tzinfo=UTC)),
        (datetime(2028, 2, 29, 1, 0, tzinfo=UTC), datetime(2026, 2, 28, 1, 0, tzinfo=UTC)),
        (datetime(2027, 3, 31, 1, 0, tzinfo=UTC), datetime(2025, 3, 31, 1, 0, tzinfo=UTC)),
    ],
)
def test_months_ago(moment: datetime, expected: datetime) -> None:
    assert service.months_ago(moment, 24) == expected
    assert service.months_ago(datetime(2027, 3, 31, tzinfo=UTC), 1) == datetime(
        2027, 2, 28, tzinfo=UTC
    )


async def test_retention_boundaries(sm: SM) -> None:
    uid = await user(sm, 100)
    two_years = riga(2024, 12, 7, 12, 0)
    await add(sm, uid, "madamei 1", at=two_years - SECOND)  # 1: deleted with its raw text
    await add(sm, uid, "madamei 2", at=two_years)  # 2: kept
    await add(sm, uid, "madamei 3")  # 3: raw text 30 days old
    await add(sm, uid, "madamei 4")  # 4: raw text 30 days and a second old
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
        assert await service.weekly_recipients(s, monday) == [inside, other]
        item = await service.weekly_summary(s, inside, monday)
    assert item is not None
    chat_id, week = item
    assert chat_id == 1
    assert (week.income, week.expense, week.difference) == (
        Decimal("100.00"),
        Decimal("17.00"),
        Decimal("83.00"),
    )
    assert texts.weekly(week).count("EUR") == 3 + 1 + 3  # totals, one income, top three expenses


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


async def test_retention_periods_are_exact_across_the_dst_switch(sm: SM) -> None:
    now = riga(2027, 3, 29, 12, 0)  # summer time since 28 March: wall-clock days are shorter
    uid = await user(sm, 100)
    await add(sm, uid, "madamei 1")
    await add(sm, uid, "madamei 2")
    async with transaction(sm) as s:
        for entry_no, age in [(1, timedelta(days=29, hours=23, minutes=30)), (2, timedelta(30))]:
            entry_id = select(Entry.id).where(Entry.user_id == uid, Entry.entry_no == entry_no)
            stmt = update(RawMessage).where(RawMessage.entry_id == entry_id.scalar_subquery())
            await s.execute(
                stmt.values(stored_at=now.astimezone(UTC) - age - SECOND * (entry_no - 1))
            )
        almost_week = now.astimezone(UTC) - timedelta(days=6, hours=23, minutes=30)
        s.add(ProcessedUpdate(update_id=1, received_at=almost_week))

    await jobs.run_retention(sm, now)

    async with transaction(sm) as s:
        raw = set((await s.execute(select(Entry.entry_no).join(RawMessage))).scalars())
        updates = set((await s.execute(select(ProcessedUpdate.update_id))).scalars())
    assert raw == {1}
    assert updates == {1}


async def test_weekly_skips_an_account_deleted_during_the_run(sm: SM) -> None:
    uids = [await user(sm, tg) for tg in (1, 2, 3)]
    for uid in uids:
        await add(sm, uid, "kafija 2", at=NOW - timedelta(days=7))
    sent: list[int] = []

    async def send(chat_id: int, text: str) -> None:
        sent.append(chat_id)
        if chat_id == 1:
            async with transaction(sm) as s:
                await service.delete_account(s, uids[1])

    assert await jobs.run_weekly(sm, NOW, send) == 2
    assert sent == [1, 3]


async def test_slow_weekly_send_does_not_delay_retention(
    sm: SM, monkeypatch: pytest.MonkeyPatch
) -> None:
    retention_ran = asyncio.Event()

    async def stuck_weekly(sm: SM, now: datetime, send: jobs.Send) -> int:
        await asyncio.sleep(3600)
        return 0

    async def retention(sm: SM, now: datetime) -> None:
        retention_ran.set()

    start = datetime.now(UTC)
    monkeypatch.setattr(jobs, "run_weekly", stuck_weekly)
    monkeypatch.setattr(jobs, "run_retention", retention)
    monkeypatch.setattr(service, "now", lambda: start)
    monkeypatch.setattr(service, "next_weekly", lambda after: after + timedelta(seconds=0.01))
    monkeypatch.setattr(service, "next_retention", lambda after: start + timedelta(seconds=0.1))

    async def no_send(chat_id: int, text: str) -> None:
        pass

    task = asyncio.create_task(jobs.run_forever(sm, no_send))
    try:
        await asyncio.wait_for(retention_ran.wait(), timeout=2)
    finally:
        task.cancel()
