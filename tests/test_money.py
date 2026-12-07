from datetime import date, datetime
from decimal import Decimal

import pytest
from helpers import NOW, add, user
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.config import RIGA
from cik.data.db import transaction
from cik.data.models import EntryChange
from cik.errors import CikError

DEC = date(2026, 12, 1)
SM = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def december_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "now", lambda: NOW)


async def summary(sm: SM, user_id: int, month: date = DEC) -> service.Summary | None:
    async with transaction(sm) as s:
        return await service.get_summary(s, user_id, month)


async def test_summary_sums_by_direction_and_category(sm: SM) -> None:
    uid = await user(sm, 100)
    for text in ["kafija 3,50", "kafija 1,20", "veikals 73,60", "madamei 10", "alga 1 200"]:
        await add(sm, uid, text)
    result = await summary(sm, uid)
    assert result is not None
    assert result.income == Decimal("1200.00")
    assert result.expense == Decimal("88.30")
    assert result.difference == Decimal("1111.70")
    assert result.by_category == [
        ("Pārtika", Decimal("73.60")),
        ("Cits", Decimal("10.00")),
        ("Kafija", Decimal("4.70")),
    ]
    assert result.income_by_category == [("Alga", Decimal("1200.00"))]
    assert result.count == 5
    assert all(type(v) is Decimal for v in (result.income, result.expense))


async def test_summary_month_boundaries_are_riga_time(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "kafija 1", at=datetime(2026, 11, 30, 23, 30, tzinfo=RIGA))
    await add(sm, uid, "kafija 2", at=datetime(2026, 12, 1, 0, 30, tzinfo=RIGA))
    await add(sm, uid, "kafija 4", at=datetime(2026, 12, 31, 23, 59, tzinfo=RIGA))
    result = await summary(sm, uid)
    assert result is not None and result.expense == Decimal("6.00")


async def test_summary_empty_and_after_delete(sm: SM) -> None:
    uid = await user(sm, 100)
    assert await summary(sm, uid) is None
    await add(sm, uid, "kafija 3,50")
    async with transaction(sm) as s:
        await service.delete_entry(s, uid, "last")
    assert await summary(sm, uid) is None


async def set_limit(sm: SM, uid: int, amount: str) -> None:
    async with transaction(sm) as s:
        await service.set_limit(s, uid, Decimal(amount))


async def test_limit_percent_rounds_down_and_warns_once(
    sm: SM, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid = await user(sm, 100)
    await set_limit(sm, uid, "600")
    assert (await add(sm, uid, "veikals 412,40")).limit_warning is None
    warning = (await add(sm, uid, "veikals 73,60")).limit_warning
    assert warning == service.LimitWarning(Decimal("486.00"), Decimal("600.00"), 81, False)
    assert (await add(sm, uid, "maize 1")).limit_warning is None
    async with transaction(sm) as s:
        await service.edit_entry(s, uid, "last", amount=Decimal("5"))
    async with transaction(sm) as s:
        assert (await service.edit_entry(s, uid, "last", amount=Decimal("1"))).limit_warning is None
    over = (await add(sm, uid, "veikals 200")).limit_warning
    assert over is not None and over.over and over.percent == 114
    assert (await add(sm, uid, "veikals 5")).limit_warning is None
    next_month = datetime(2027, 1, 3, 10, 0, tzinfo=RIGA)
    monkeypatch.setattr(service, "now", lambda: next_month)
    again = (await add(sm, uid, "veikals 700", at=next_month)).limit_warning
    assert again is not None and again.over


async def test_editing_an_older_month_leaves_current_warnings_alone(sm: SM) -> None:
    uid = await user(sm, 100)
    await set_limit(sm, uid, "600")
    await add(sm, uid, "veikals 10", at=datetime(2026, 11, 20, 12, 0, tzinfo=RIGA))
    assert (await add(sm, uid, "veikals 486")).limit_warning is not None
    async with transaction(sm) as s:
        edit = await service.edit_entry(s, uid, 1, amount=Decimal("500"))
    assert edit.limit_warning is None
    assert (await add(sm, uid, "maize 1")).limit_warning is None


async def test_no_limit_no_warning_and_income_never_warns(sm: SM) -> None:
    uid = await user(sm, 100)
    assert (await add(sm, uid, "veikals 999")).limit_warning is None
    await set_limit(sm, uid, "10")
    assert (await add(sm, uid, "alga 5000")).limit_warning is None


@pytest.mark.parametrize("text", ["kafija 0", "kafija 1 000 000,01"])
async def test_amount_bounds_rejected(sm: SM, text: str) -> None:
    uid = await user(sm, 100)
    with pytest.raises(CikError) as e:
        await add(sm, uid, text)
    assert e.value.code == "AMOUNT_INVALID"
    async with transaction(sm) as s:
        assert await service.list_entries(s, uid) == ([], 0)


async def test_amount_upper_bound_accepted_and_limit_bounds(sm: SM) -> None:
    uid = await user(sm, 100)
    assert (await add(sm, uid, "alga 1 000 000")).entry.amount == Decimal("1000000.00")
    for bad in ["0", "1000000.01", "-1"]:
        with pytest.raises(CikError):
            await set_limit(sm, uid, bad)


async def test_edit_and_delete_write_entry_change(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "kafija 3,50")
    async with transaction(sm) as s:
        result = await service.edit_entry_from_text(s, uid, 1, "3")
    assert (result.old.amount, result.new.amount) == (Decimal("3.50"), Decimal("3.00"))
    async with transaction(sm) as s:
        result = await service.edit_entry_from_text(s, uid, 1, "transports")
    assert (result.old.category, result.new.category) == ("Kafija", "Transports")
    async with transaction(sm) as s:
        await service.delete_entry(s, uid, 1)
    async with transaction(sm) as s:
        rows = (await s.execute(select(EntryChange).order_by(EntryChange.id))).scalars().all()
    assert [r.change_type for r in rows] == ["edit", "edit", "delete"]
    assert rows[0].old_values["amount"] == "3.50" and rows[0].new_values["amount"] == "3.00"
    assert rows[2].new_values is None


async def test_failed_edit_rolls_back_entry_change(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "kafija 3,50")
    with pytest.raises(CikError) as e:
        async with transaction(sm) as s:
            await service.edit_entry(s, uid, 1, amount=Decimal("3.50"))
    assert e.value.code == "NOTHING_TO_CHANGE"
    async with transaction(sm) as s:
        assert (await s.execute(select(EntryChange))).first() is None


async def test_entry_numbers_are_not_reused(sm: SM) -> None:
    uid = await user(sm, 100)
    await add(sm, uid, "kafija 1")
    await add(sm, uid, "kafija 2")
    async with transaction(sm) as s:
        await service.delete_entry(s, uid, "last")
    assert (await add(sm, uid, "kafija 3")).entry.entry_no == 3
