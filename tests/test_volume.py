import time
from datetime import timedelta
from decimal import Decimal

from helpers import NOW, add, user
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data import repo
from cik.data.db import transaction
from cik.data.models import Entry
from cik.telegram import texts

SM = async_sessionmaker[AsyncSession]


async def fill(sm: SM, user_id: int, n: int) -> tuple[Decimal, Decimal]:
    """n entries this month in bulk; returns the known (income, expense) totals."""
    async with transaction(sm) as s:
        cats = [c for c in await repo.categories(s, user_id) if c.user_id is None]
        rows, totals = [], {"income": Decimal(0), "expense": Decimal(0)}
        for i in range(n):
            direction = "income" if i % 5 == 0 else "expense"
            of_kind = [c for c in cats if c.kind == direction]
            amount = Decimal(i % 97 + 1) + Decimal(i % 100) / 100
            totals[direction] += amount
            rows.append(
                {
                    "user_id": user_id,
                    "entry_no": i + 1,
                    "direction": direction,
                    "amount": amount,
                    "category_id": of_kind[i % len(of_kind)].id,
                    "occurred_at": NOW - timedelta(minutes=i),
                    "source_message_id": i + 1,
                }
            )
        await s.execute(insert(Entry), rows)
    return totals["income"], totals["expense"]


async def summary(sm: SM, user_id: int) -> service.Summary | None:
    async with transaction(sm) as s:
        return await service.get_summary(s, user_id, service.month_of(NOW))


async def test_200_entry_control_set_totals(sm: SM) -> None:
    uid, other = await user(sm, 100), await user(sm, 200)
    income, expense = await fill(sm, uid, 200)
    await fill(sm, other, 50)

    result = await summary(sm, uid)

    assert result is not None
    assert (result.income, result.expense, result.count) == (income, expense, 200)
    assert sum(t for _, t in result.by_category) == expense
    assert sum(t for _, t in result.income_by_category) == income


async def test_summary_of_1000_entries_under_one_second(sm: SM) -> None:
    uid = await user(sm, 100)
    await fill(sm, uid, 1000)

    started = time.perf_counter()
    result = await summary(sm, uid)
    assert result is not None
    texts.summary(result, NOW)
    elapsed = time.perf_counter() - started

    assert result.count == 1000
    assert elapsed < 1.0


async def test_given_money_is_an_expense(sm: SM) -> None:
    uid = await user(sm, 100)
    r = await add(sm, uid, "iedevu Jānim 20 par degvielu")
    assert (r.entry.direction, r.entry.amount, r.entry.currency) == (
        "expense",
        Decimal("20.00"),
        "EUR",
    )
