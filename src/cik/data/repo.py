"""Data access. Every entry query carries WHERE user_id = :user_id (K3, 3.2.).

The exceptions are the scheduled-job queries at the end, which are never driven by a user.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from cik.data.models import (
    AppUser,
    Category,
    Entry,
    EntryChange,
    ProcessedUpdate,
    RawMessage,
    SpendingLimit,
    UserKeyword,
)


async def upsert_user(s: AsyncSession, telegram_user_id: int, chat_id: int) -> int:
    stmt = (
        insert(AppUser)
        .values(telegram_user_id=telegram_user_id, chat_id=chat_id)
        .on_conflict_do_update(index_elements=["telegram_user_id"], set_={"chat_id": chat_id})
        .returning(AppUser.id)
    )
    return (await s.execute(stmt)).scalar_one()


async def find_user_id(s: AsyncSession, telegram_user_id: int) -> int | None:
    stmt = select(AppUser.id).where(AppUser.telegram_user_id == telegram_user_id)
    return (await s.execute(stmt)).scalar_one_or_none()


async def get_user(s: AsyncSession, user_id: int) -> AppUser | None:
    return await s.get(AppUser, user_id, with_for_update=True)


async def delete_user(s: AsyncSession, user_id: int) -> None:
    """ON DELETE CASCADE removes the user's entries, changes, limit and texts."""
    await s.execute(delete(AppUser).where(AppUser.id == user_id))


async def claim_update(s: AsyncSession, update_id: int) -> bool:
    stmt = (
        insert(ProcessedUpdate)
        .values(update_id=update_id)
        .on_conflict_do_nothing()
        .returning(ProcessedUpdate.update_id)
    )
    return (await s.execute(stmt)).scalar_one_or_none() is not None


async def categories(s: AsyncSession, user_id: int) -> list[Category]:
    """Built-in categories and the user's own, own first."""
    stmt = (
        select(Category)
        .where(or_(Category.user_id.is_(None), Category.user_id == user_id))
        .order_by(Category.user_id.nulls_last(), Category.id)
    )
    return list((await s.execute(stmt)).scalars())


async def category_usage(s: AsyncSession, user_id: int, since: datetime) -> dict[int, int]:
    """Entries per category id since the given time."""
    stmt = (
        select(Entry.category_id, func.count())
        .where(Entry.user_id == user_id, Entry.occurred_at >= since)
        .group_by(Entry.category_id)
    )
    return {c: n for c, n in (await s.execute(stmt)).all()}


async def learned_category(
    s: AsyncSession, user_id: int, words: tuple[str, ...], kind: str
) -> int | None:
    """The category the user last filed one of these words under, of the given kind."""
    stmt = (
        select(UserKeyword.category_id)
        .where(
            UserKeyword.user_id == user_id, UserKeyword.kind == kind, UserKeyword.word.in_(words)
        )
        .order_by(UserKeyword.updated_at.desc())
        .limit(1)
    )
    return (await s.execute(stmt)).scalar_one_or_none()


async def learn(
    s: AsyncSession, user_id: int, kind: str, words: list[str], category_id: int
) -> None:
    """Files the words under the category for this kind only."""
    if not words:
        return
    rows = [
        {"user_id": user_id, "kind": kind, "word": w, "category_id": category_id} for w in words
    ]
    stmt = insert(UserKeyword).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["user_id", "kind", "word"],
        set_={"category_id": stmt.excluded.category_id, "updated_at": func.now()},
    )
    await s.execute(stmt)


async def raw_text(s: AsyncSession, user_id: int, entry_id: int) -> str | None:
    stmt = (
        select(RawMessage.text)
        .join(Entry, Entry.id == RawMessage.entry_id)
        .where(Entry.user_id == user_id, RawMessage.entry_id == entry_id)
    )
    return (await s.execute(stmt)).scalar_one_or_none()


async def take_entry_no(s: AsyncSession, user_id: int) -> int:
    stmt = (
        update(AppUser)
        .where(AppUser.id == user_id)
        .values(next_entry_no=AppUser.next_entry_no + 1)
        .returning(AppUser.next_entry_no - 1)
    )
    return (await s.execute(stmt)).scalar_one()


async def find_entry(s: AsyncSession, user_id: int, entry_no: int) -> Entry | None:
    stmt = select(Entry).where(Entry.user_id == user_id, Entry.entry_no == entry_no)
    return (await s.execute(stmt.with_for_update())).scalar_one_or_none()


async def find_entry_by_id(s: AsyncSession, user_id: int, entry_id: int) -> Entry | None:
    stmt = select(Entry).where(Entry.user_id == user_id, Entry.id == entry_id)
    return (await s.execute(stmt.with_for_update())).scalar_one_or_none()


async def find_entry_by_message(s: AsyncSession, user_id: int, message_id: int) -> Entry | None:
    stmt = select(Entry).where(Entry.user_id == user_id, Entry.source_message_id == message_id)
    return (await s.execute(stmt)).scalar_one_or_none()


async def last_entry_no(s: AsyncSession, user_id: int) -> int | None:
    stmt = select(func.max(Entry.entry_no)).where(Entry.user_id == user_id)
    return (await s.execute(stmt)).scalar_one()


async def list_entries(
    s: AsyncSession, user_id: int, offset: int, limit: int
) -> tuple[list[Entry], int]:
    stmt = (
        select(Entry)
        .where(Entry.user_id == user_id)
        .order_by(Entry.entry_no.desc())
        .offset(offset)
        .limit(limit)
    )
    total = select(func.count()).select_from(Entry).where(Entry.user_id == user_id)
    return list((await s.execute(stmt)).scalars()), (await s.execute(total)).scalar_one()


async def all_entries(s: AsyncSession, user_id: int) -> list[Entry]:
    stmt = select(Entry).where(Entry.user_id == user_id).order_by(Entry.entry_no)
    return list((await s.execute(stmt)).scalars())


async def month_totals(
    s: AsyncSession, user_id: int, start: datetime, end: datetime
) -> list[tuple[str, int, Decimal, int]]:
    """(direction, category_id, sum, count) rows for entries in [start, end)."""
    stmt = (
        select(Entry.direction, Entry.category_id, func.sum(Entry.amount), func.count())
        .where(Entry.user_id == user_id, Entry.occurred_at >= start, Entry.occurred_at < end)
        .group_by(Entry.direction, Entry.category_id)
    )
    return [(d, c, total, n) for d, c, total, n in (await s.execute(stmt)).all()]


async def month_expenses(s: AsyncSession, user_id: int, start: datetime, end: datetime) -> Decimal:
    stmt = select(func.coalesce(func.sum(Entry.amount), 0)).where(
        Entry.user_id == user_id,
        Entry.direction == "expense",
        Entry.occurred_at >= start,
        Entry.occurred_at < end,
    )
    return Decimal((await s.execute(stmt)).scalar_one())


async def stored_counts(s: AsyncSession, user_id: int) -> dict[str, int]:
    """Rows the user owns per table (DR-03)."""
    counts = {
        "entry": select(func.count()).select_from(Entry).where(Entry.user_id == user_id),
        "entry_change": select(func.count())
        .select_from(EntryChange)
        .where(EntryChange.user_id == user_id),
        "raw_message": select(func.count())
        .select_from(RawMessage)
        .join(Entry, Entry.id == RawMessage.entry_id)
        .where(Entry.user_id == user_id),
        "category": select(func.count()).select_from(Category).where(Category.user_id == user_id),
        "user_keyword": select(func.count(func.distinct(UserKeyword.word))).where(
            UserKeyword.user_id == user_id
        ),
    }
    return {name: (await s.execute(stmt)).scalar_one() for name, stmt in counts.items()}


async def get_limit(s: AsyncSession, user_id: int) -> SpendingLimit | None:
    stmt = select(SpendingLimit).where(SpendingLimit.user_id == user_id).with_for_update()
    return (await s.execute(stmt)).scalar_one_or_none()


async def delete_before(
    s: AsyncSession, column: InstrumentedAttribute[datetime], before: datetime
) -> int:
    """Retention job: rows of every user whose column is older than before."""
    result = await s.execute(delete(column.class_).where(column < before))
    return result.rowcount


async def users_with_entries(s: AsyncSession, start: datetime, end: datetime) -> list[int]:
    """Weekly job: ids of every user with an entry in [start, end)."""
    has_entry = exists().where(
        Entry.user_id == AppUser.id, Entry.occurred_at >= start, Entry.occurred_at < end
    )
    stmt = select(AppUser.id).where(has_entry).order_by(AppUser.id)
    return list((await s.execute(stmt)).scalars())
