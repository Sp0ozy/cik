"""Service layer: all business rules (K3 operations API-03..API-10).

Every operation takes a session that is already inside a transaction (cik.data.db.transaction)
and the internal user_id taken from a verified update, never from message text.
"""

import calendar
import csv
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from cik import errors
from cik.categories import CATEGORIES, CATEGORY_CODES, CATEGORY_IDS
from cik.config import RIGA
from cik.data import repo
from cik.data.models import (
    AppUser,
    Entry,
    EntryChange,
    ProcessedUpdate,
    RawMessage,
    SpendingLimit,
)
from cik.model import ModelClient, guess_category
from cik.parser import category_from_text, check_amount, parse_amount, parse_message


@dataclass(frozen=True)
class EntryId:
    """The internal entry id: buttons carry it, so a stale button never hits a reused number."""

    id: int


EntryRef = int | Literal["last"] | EntryId
PAGE_SIZE = 5
MODEL_CALLS_PER_DAY = 50  # R-05
RETENTION_AT = time(3, 0)  # daily, Riga (DR-09)
WEEKLY_AT = time(9, 0)  # Mondays, Riga (FR-10)


@dataclass(frozen=True)
class EntryView:
    entry_no: int
    direction: str
    amount: Decimal
    currency: str
    category: str | None
    source: str | None
    occurred_at: datetime
    id: int


@dataclass(frozen=True)
class LimitWarning:
    spent: Decimal
    limit: Decimal
    percent: int  # rounded down (K3, 2.3.)
    over: bool


@dataclass(frozen=True)
class AddResult:
    entry: EntryView
    needs_category: bool
    limit_warning: LimitWarning | None
    duplicate: bool


@dataclass(frozen=True)
class EditResult:
    old: EntryView
    new: EntryView
    limit_warning: LimitWarning | None


@dataclass(frozen=True)
class Summary:
    month: date  # first day of the period: the month, or the Monday for a weekly summary
    income: Decimal
    expense: Decimal
    by_category: list[tuple[str, Decimal]]
    count: int

    @property
    def difference(self) -> Decimal:
        return self.income - self.expense


def now() -> datetime:
    """Current time in Riga; tests replace it to move the clock."""
    return datetime.now(RIGA)


def month_of(moment: datetime) -> date:
    return moment.astimezone(RIGA).date().replace(day=1)


def month_bounds(month: date) -> tuple[datetime, datetime]:
    nxt = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    return datetime.combine(month, time(), RIGA), datetime.combine(nxt, time(), RIGA)


def _view(e: Entry) -> EntryView:
    category = CATEGORY_CODES[e.category_id] if e.category_id else None
    return EntryView(
        e.entry_no, e.direction, e.amount, e.currency, category, e.source, e.occurred_at, e.id
    )


def _values(v: EntryView) -> dict[str, Any]:
    return {
        "amount": str(v.amount),
        "direction": v.direction,
        "category": v.category,
        "source": v.source,
        "occurred_at": v.occurred_at.isoformat(),
    }


async def register_user(s: AsyncSession, telegram_user_id: int, chat_id: int) -> int:
    """API-03: idempotent; returns the internal user id."""
    return await repo.upsert_user(s, telegram_user_id, chat_id)


async def get_user_id(s: AsyncSession, telegram_user_id: int) -> int:
    user_id = await repo.find_user_id(s, telegram_user_id)
    if user_id is None:
        raise errors.user_not_registered()
    return user_id


async def _user(s: AsyncSession, user_id: int) -> AppUser:
    user = await repo.get_user(s, user_id)
    if user is None:
        raise errors.user_not_registered()
    return user


async def get_model_consent(s: AsyncSession, user_id: int) -> bool | None:
    """None: the user has not been asked yet."""
    return (await _user(s, user_id)).model_consent


async def set_model_consent(s: AsyncSession, user_id: int, consent: bool) -> None:
    """API-16: consent or withdrawal, with its time (DR-02)."""
    user = await _user(s, user_id)
    user.model_consent, user.model_consent_at = consent, datetime.now(UTC)


async def _model_category(
    s: AsyncSession, user_id: int, text: str, model: ModelClient
) -> str | None:
    """FR-05 only with consent (DR-02) and at most MODEL_CALLS_PER_DAY per Riga day (R-05)."""
    user = await _user(s, user_id)
    if not user.model_consent:
        return None
    today = now().date()
    if user.model_calls_day != today:
        user.model_calls_day, user.model_calls_n = today, 0
    if user.model_calls_n >= MODEL_CALLS_PER_DAY:
        return None
    user.model_calls_n += 1
    # shortcut: the call runs inside the update's transaction and holds a connection for up
    # to 5 s; move it out of the transaction if the connection pool ever runs short.
    code = await guess_category(model, text)
    return None if code == "cits" else code


async def delete_account(s: AsyncSession, user_id: int) -> None:
    """API-17 (DR-05): everything of the user, in the caller's single transaction."""
    await repo.delete_user(s, user_id)


async def claim_update(s: AsyncSession, update_id: int) -> bool:
    """False if this update_id was already processed (NFR-11)."""
    return await repo.claim_update(s, update_id)


async def _check_limit(s: AsyncSession, user_id: int, at: datetime) -> LimitWarning | None:
    """80 % and over-limit warnings, each at most once per month (FR-07).

    Only entries of the current Riga month count; older months never touch the markers.
    """
    month = month_of(at)
    if month != month_of(now()):
        return None
    lim = await repo.get_limit(s, user_id)
    if lim is None:
        return None
    spent = await repo.month_expenses(s, user_id, *month_bounds(month))
    percent = int((spent * 100 / lim.amount).to_integral_value(ROUND_FLOOR))
    if spent > lim.amount:
        if lim.warned_over_month == month:
            return None
        lim.warned_over_month = lim.warned_80_month = month
        return LimitWarning(spent, lim.amount, percent, True)
    if percent >= 80 and lim.warned_80_month != month:
        lim.warned_80_month = month
        return LimitWarning(spent, lim.amount, percent, False)
    return None


async def add_entry(
    s: AsyncSession,
    user_id: int,
    text: str,
    occurred_at: datetime,
    source_message_id: int,
    model: ModelClient | None = None,
) -> AddResult:
    """API-04. A repeated source_message_id returns the existing entry.

    An expense without a known category goes to the model (if any); on any model failure it
    is saved as "cits" and the user is asked (NFR-02).
    """
    existing = await repo.find_entry_by_message(s, user_id, source_message_id)
    if existing is not None:
        return AddResult(_view(existing), False, None, True)
    parsed = parse_message(text)
    expense = parsed.direction == "expense"
    entry_no = await repo.take_entry_no(s, user_id)
    category, parsed_by = parsed.category, "parser"
    if expense and category is None and model is not None:
        category = await _model_category(s, user_id, text, model)
        parsed_by = "model" if category else "parser"
    entry = Entry(
        user_id=user_id,
        entry_no=entry_no,
        direction=parsed.direction,
        amount=parsed.amount,
        currency="EUR",
        category_id=CATEGORY_IDS[category or "cits"] if expense else None,
        source=parsed.source,
        occurred_at=occurred_at,
        source_message_id=source_message_id,
        parsed_by=parsed_by,
    )
    s.add(entry)
    await s.flush()
    if expense and parsed.category is None:
        s.add(RawMessage(entry_id=entry.id, text=text))
    warning = await _check_limit(s, user_id, occurred_at) if expense else None
    return AddResult(_view(entry), expense and category is None, warning, False)


async def _resolve(s: AsyncSession, user_id: int, ref: EntryRef) -> Entry:
    if isinstance(ref, EntryId):
        entry = await repo.find_entry_by_id(s, user_id, ref.id)
    else:
        entry_no = await repo.last_entry_no(s, user_id) if ref == "last" else ref
        entry = await repo.find_entry(s, user_id, entry_no) if entry_no is not None else None
    if entry is None:
        raise errors.entry_not_found()
    return entry


async def get_entry(s: AsyncSession, user_id: int, ref: EntryRef) -> EntryView:
    return _view(await _resolve(s, user_id, ref))


async def edit_entry(
    s: AsyncSession,
    user_id: int,
    ref: EntryRef,
    amount: Decimal | None = None,
    category_code: str | None = None,
) -> EditResult:
    """API-06 (and API-05 set_category). Writes entry_change in the same transaction."""
    entry = await _resolve(s, user_id, ref)
    old = _view(entry)
    if amount is not None:
        entry.amount = check_amount(amount)
    if category_code is not None:
        if category_code not in CATEGORIES or entry.direction == "income":
            raise errors.category_unknown()
        entry.category_id = CATEGORY_IDS[category_code]
    new = _view(entry)
    if new == old:
        raise errors.nothing_to_change()
    entry.updated_at = datetime.now(UTC)
    s.add(
        EntryChange(
            user_id=user_id,
            entry_no=entry.entry_no,
            change_type="edit",
            old_values=_values(old),
            new_values=_values(new),
        )
    )
    await s.flush()
    warning = None
    if entry.direction == "expense" and new.amount != old.amount:
        warning = await _check_limit(s, user_id, entry.occurred_at)
    return EditResult(old, new, warning)


async def set_category(s: AsyncSession, user_id: int, ref: EntryRef, code: str) -> EditResult:
    """API-05: answer to the category question (S-05)."""
    return await edit_entry(s, user_id, ref, category_code=code)


async def edit_entry_from_text(
    s: AsyncSession, user_id: int, ref: EntryRef, text: str
) -> EditResult:
    """A typed new value: an amount ("3,00") or a category ("transports")."""
    try:
        return await edit_entry(s, user_id, ref, amount=parse_amount(text))
    except errors.CikError as e:
        if e.code != "AMOUNT_NOT_FOUND":
            raise
    code = category_from_text(text)
    if code is None:
        raise errors.nothing_to_change()
    return await edit_entry(s, user_id, ref, category_code=code)


async def delete_entry(s: AsyncSession, user_id: int, ref: EntryRef) -> EntryView:
    """API-07. The entry_change row keeps the old values."""
    entry = await _resolve(s, user_id, ref)
    old = _view(entry)
    s.add(
        EntryChange(
            user_id=user_id,
            entry_no=entry.entry_no,
            change_type="delete",
            old_values=_values(old),
            new_values=None,
        )
    )
    await s.delete(entry)
    await s.flush()
    return old


async def list_entries(s: AsyncSession, user_id: int, page: int = 1) -> tuple[list[EntryView], int]:
    """API-08: newest first, PAGE_SIZE per page; returns (entries, total count)."""
    rows, total = await repo.list_entries(s, user_id, (max(page, 1) - 1) * PAGE_SIZE, PAGE_SIZE)
    return [_view(e) for e in rows], total


async def get_summary(s: AsyncSession, user_id: int, month: date) -> Summary | None:
    """API-09: None when the month has no entries (empty state)."""
    rows = await repo.month_totals(s, user_id, *month_bounds(month))
    return _summarize(month, rows) if rows else None


def _summarize(start: date, rows: list[tuple[str, int | None, Decimal, int]]) -> Summary:
    income = sum((total for d, _, total, _ in rows if d == "income"), Decimal(0))
    by_category = sorted(
        ((CATEGORY_CODES[c], total) for d, c, total, _ in rows if d == "expense" and c),
        key=lambda item: item[1],
        reverse=True,
    )
    expense = sum((total for _, total in by_category), Decimal(0))
    return Summary(start, income, expense, by_category, sum(n for *_, n in rows))


async def export_csv(s: AsyncSession, user_id: int) -> bytes | None:
    """API-14: all entries as CSV for a Latvian Excel (UTF-8 with BOM, ";", decimal comma).

    None when the user has no entries.
    """
    entries = await repo.all_entries(s, user_id)
    if not entries:
        return None
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["nr", "datums", "virziens", "summa", "valūta", "kategorija", "avots"])
    for e in entries:
        writer.writerow(
            [
                e.entry_no,
                e.occurred_at.astimezone(RIGA).strftime("%Y-%m-%d %H:%M"),
                _cell("izdevums" if e.direction == "expense" else "ienākums"),
                str(e.amount).replace(".", ","),
                _cell(e.currency),
                _cell(CATEGORIES[CATEGORY_CODES[e.category_id]] if e.category_id else ""),
                _cell(e.source or ""),
            ]
        )
    return out.getvalue().encode("utf-8-sig")


def _cell(text: str) -> str:
    """A text cell Excel would read as a formula gets a leading apostrophe."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


async def set_limit(s: AsyncSession, user_id: int, amount: Decimal | None) -> Decimal | None:
    """API-10: None removes the limit. A new limit resets this month's warnings."""
    lim = await repo.get_limit(s, user_id)
    if amount is None:
        if lim is not None:
            await s.delete(lim)
        return None
    amount = check_amount(amount)
    if lim is None:
        s.add(SpendingLimit(user_id=user_id, amount=amount, currency="EUR"))
    else:
        lim.amount, lim.warned_80_month, lim.warned_over_month = amount, None, None
    await s.flush()
    return amount


async def get_limit(s: AsyncSession, user_id: int) -> Decimal | None:
    lim = await repo.get_limit(s, user_id)
    return lim.amount if lim else None


def _riga_at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, RIGA).astimezone(UTC)


def next_retention(now: datetime) -> datetime:
    """The first daily retention time strictly after now, in UTC."""
    now = now.astimezone(UTC)
    today = now.astimezone(RIGA).date()
    due = _riga_at(today, RETENTION_AT)
    return due if due > now else _riga_at(today + timedelta(days=1), RETENTION_AT)


def next_weekly(now: datetime) -> datetime:
    """The first Monday summary time strictly after now, in UTC."""
    now = now.astimezone(UTC)
    today = now.astimezone(RIGA).date()
    monday = today - timedelta(days=today.weekday())
    due = _riga_at(monday, WEEKLY_AT)
    return due if due > now else _riga_at(monday + timedelta(days=7), WEEKLY_AT)


def months_ago(moment: datetime, months: int) -> datetime:
    """Same day and clock, months calendar months earlier; the month's last day if shorter."""
    year, month0 = divmod(moment.year * 12 + moment.month - 1 - months, 12)
    day = min(moment.day, calendar.monthrange(year, month0 + 1)[1])
    return moment.replace(year=year, month=month0 + 1, day=day)


async def purge_expired(s: AsyncSession, now: datetime) -> dict[str, int]:
    """DR-09: entries and their changes after 24 months, texts after 30 days, updates after 7.

    Cutoffs are counted in UTC, so a DST switch cannot shorten a period by an hour.
    """
    now = now.astimezone(UTC)
    two_years = months_ago(now, 24)
    return {
        "entry": await repo.delete_before(s, Entry.occurred_at, two_years),
        "entry_change": await repo.delete_before(s, EntryChange.changed_at, two_years),
        "raw_message": await repo.delete_before(s, RawMessage.stored_at, now - timedelta(30)),
        "processed_update": await repo.delete_before(
            s, ProcessedUpdate.received_at, now - timedelta(7)
        ),
    }


def last_week(now: datetime) -> tuple[datetime, datetime]:
    """[Monday 00:00, next Monday 00:00) of the previous week in Riga time."""
    today = now.astimezone(RIGA).date()
    monday = today - timedelta(days=today.weekday())
    start = datetime.combine(monday - timedelta(days=7), time(), RIGA)
    return start, datetime.combine(monday, time(), RIGA)


async def weekly_recipients(s: AsyncSession, now: datetime) -> list[int]:
    """FR-10: user ids with an entry in the previous week."""
    return await repo.users_with_entries(s, *last_week(now))


async def weekly_summary(
    s: AsyncSession, user_id: int, now: datetime
) -> tuple[int, Summary] | None:
    """(chat_id, previous week's summary), or None if the user is gone or has no entries.

    Locks the user row, so an account deletion waits until the caller's transaction ends.
    """
    user = await repo.get_user(s, user_id)
    if user is None:
        return None
    start, end = last_week(now)
    rows = await repo.month_totals(s, user_id, start, end)
    return (user.chat_id, _summarize(start.date(), rows)) if rows else None
