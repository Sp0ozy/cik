"""Service layer: all business rules (K3 operations API-03..API-10).

Every operation takes a session that is already inside a transaction (cik.data.db.transaction)
and the internal user_id taken from a verified update, never from message text.
"""

import calendar
import csv
import io
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from cik import errors
from cik.categories import EXPENSE, INCOME, OTHER
from cik.config import RIGA
from cik.data import repo
from cik.data.models import (
    AppUser,
    Category,
    Entry,
    EntryChange,
    ProcessedUpdate,
    RawMessage,
    SpendingLimit,
)
from cik.model import ModelClient, guess_category
from cik.parser import (
    Choice,
    check_amount,
    learnable_words,
    match_category,
    name_key,
    parse_amount,
    parse_message,
    suggest,
)


@dataclass(frozen=True)
class EntryId:
    """The internal entry id: buttons carry it, so a stale button never hits a reused number."""

    id: int


EntryRef = int | Literal["last"] | EntryId
PAGE_SIZE = 5
MODEL_CALLS_PER_DAY = 50  # R-05
MAX_OWN_CATEGORIES = 30  # per user, both kinds together
MAX_NAME = 30
RETENTION_AT = time(3, 0)  # daily, Riga (DR-09)
WEEKLY_AT = time(9, 0)  # Mondays, Riga (FR-10)


@dataclass(frozen=True)
class EntryView:
    entry_no: int
    direction: str
    amount: Decimal
    currency: str
    category: str  # display name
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
    suggestions: list[Choice] = field(default_factory=list)  # when needs_category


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
    by_category: list[tuple[str, Decimal]]  # expenses by category name, largest first
    income_by_category: list[tuple[str, Decimal]]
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


Categories = dict[int, Choice]


async def _categories(s: AsyncSession, user_id: int) -> Categories:
    """Built-in categories of both kinds and the user's own, by id."""
    rows = await repo.categories(s, user_id)
    return {c.id: Choice(c.id, c.kind, c.code, c.name_lv) for c in rows}


def _builtin(cats: Categories, kind: str, code: str) -> Choice:
    return next(c for c in cats.values() if (c.kind, c.code) == (kind, code))


def _view(e: Entry, cats: Categories) -> EntryView:
    name = cats[e.category_id].name
    return EntryView(
        e.entry_no, e.direction, e.amount, e.currency, name, e.source, e.occurred_at, e.id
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
    s: AsyncSession, user_id: int, text: str, model: ModelClient, choices: list[Choice]
) -> Choice | None:
    """FR-05 only with consent (DR-02) and at most MODEL_CALLS_PER_DAY per Riga day (R-05).

    The model may answer only with one of choices: a built-in code or an own category name.
    """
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
    allowed = {c.code or c.name: c for c in choices}
    answer = await guess_category(
        model, text, choices[0].kind, {a: c.name for a, c in allowed.items()}
    )
    chosen = allowed.get(answer) if answer else None
    return None if chosen is None or chosen.code == OTHER else chosen


@dataclass(frozen=True)
class MyData:
    entries: int
    changes: int
    texts: int
    own_categories: int
    learned_words: int
    limit: Decimal | None
    model_consent: bool | None
    model_consent_at: datetime | None


async def get_my_data(s: AsyncSession, user_id: int) -> MyData:
    """API-16 get_my_data (DR-03): what is stored about the user."""
    user = await _user(s, user_id)
    n = await repo.stored_counts(s, user_id)
    return MyData(
        n["entry"],
        n["entry_change"],
        n["raw_message"],
        n["category"],
        n["user_keyword"],
        await get_limit(s, user_id),
        user.model_consent,
        user.model_consent_at,
    )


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

    The category comes from, in order: a word the user filed before (user_keyword), the
    keyword dictionary, the model (if any; the model's answer is not learned). Otherwise the
    entry is saved as "cits" of its kind and the user is asked (NFR-02).
    """
    cats = await _categories(s, user_id)
    existing = await repo.find_entry_by_message(s, user_id, source_message_id)
    if existing is not None:
        return AddResult(_view(existing, cats), False, None, True)
    parsed = parse_message(text)
    kind = parsed.direction
    entry_no = await repo.take_entry_no(s, user_id)
    category_id = await repo.learned_category(s, user_id, parsed.words, kind)
    parsed_by = "user" if category_id else "parser"
    if category_id is None and parsed.category is not None:
        category_id = _builtin(cats, kind, parsed.category).id
    if category_id is None and model is not None:
        guess = await _model_category(s, user_id, text, model, _of_kind(cats, kind))
        if guess is not None:
            category_id, parsed_by = guess.id, "model"
    entry = Entry(
        user_id=user_id,
        entry_no=entry_no,
        direction=kind,
        amount=parsed.amount,
        currency="EUR",
        category_id=category_id or _builtin(cats, kind, OTHER).id,
        source=parsed.source,
        occurred_at=occurred_at,
        source_message_id=source_message_id,
        parsed_by=parsed_by,
    )
    s.add(entry)
    await s.flush()
    if parsed.category is None or parsed_by != "parser":
        s.add(RawMessage(entry_id=entry.id, text=text))  # kept to learn from a later answer
    warning = await _check_limit(s, user_id, occurred_at) if kind == EXPENSE else None
    if category_id is not None:
        return AddResult(_view(entry, cats), False, warning, False)
    year = datetime(now().year, 1, 1, tzinfo=RIGA)
    usage = await repo.category_usage(s, user_id, year)
    options = suggest(parsed.words, _of_kind(cats, kind), usage)
    return AddResult(_view(entry, cats), True, warning, False, options)


def _of_kind(cats: Categories, kind: str) -> list[Choice]:
    return [c for c in cats.values() if c.kind == kind]


async def category_choices(s: AsyncSession, user_id: int, ref: EntryRef) -> list[Choice]:
    """Every category the entry can move to: the user's own first, then the built-ins."""
    entry = await _resolve(s, user_id, ref)
    cats = await _categories(s, user_id)
    return [c for c in _of_kind(cats, entry.direction) if c.id != entry.category_id]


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
    entry = await _resolve(s, user_id, ref)
    return _view(entry, await _categories(s, user_id))


async def edit_entry(
    s: AsyncSession,
    user_id: int,
    ref: EntryRef,
    amount: Decimal | None = None,
    category_id: int | None = None,
) -> EditResult:
    """API-06 (and API-05 set_category). Writes entry_change in the same transaction.

    The category must be a built-in or the user's own one of the entry's kind. A new category
    is learned for the words of the entry's text, if the text is still kept (raw_message).
    """
    entry = await _resolve(s, user_id, ref)
    cats = await _categories(s, user_id)
    old = _view(entry, cats)
    if amount is not None:
        entry.amount = check_amount(amount)
    if category_id is not None:
        chosen = cats.get(category_id)
        if chosen is None or chosen.kind != entry.direction:
            raise errors.category_unknown()
        entry.category_id = chosen.id
    new = _view(entry, cats)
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
    if new.category != old.category:
        text = await repo.raw_text(s, user_id, entry.id)
        if text is not None:
            await repo.learn(s, user_id, entry.direction, learnable_words(text), entry.category_id)
    warning = None
    if entry.direction == EXPENSE and new.amount != old.amount:
        warning = await _check_limit(s, user_id, entry.occurred_at)
    return EditResult(old, new, warning)


async def set_category(
    s: AsyncSession, user_id: int, ref: EntryRef, category_id: int
) -> EditResult:
    """API-05: answer to the category question (S-05)."""
    return await edit_entry(s, user_id, ref, category_id=category_id)


async def set_category_by_name(
    s: AsyncSession, user_id: int, ref: EntryRef, text: str
) -> EditResult:
    """The category question answered by typing: an existing category of the entry's kind
    (same name_key, or a keyword), else a new own category with that name."""
    entry = await _resolve(s, user_id, ref)
    cats = await _categories(s, user_id)
    chosen = match_category(text, _of_kind(cats, entry.direction))
    if chosen is not None:
        return await edit_entry(s, user_id, ref, category_id=chosen.id)
    name = " ".join(text.split())
    if not name_key(name) or len(name) > MAX_NAME:
        raise errors.category_name_invalid(MAX_NAME)
    if sum(c.code is None for c in cats.values()) >= MAX_OWN_CATEGORIES:
        raise errors.too_many_categories(MAX_OWN_CATEGORIES)
    own = Category(name_lv=name, kind=entry.direction, user_id=user_id)
    s.add(own)
    await s.flush()
    return await edit_entry(s, user_id, ref, category_id=own.id)


async def edit_entry_from_text(
    s: AsyncSession, user_id: int, ref: EntryRef, text: str
) -> EditResult:
    """A typed new value: an amount ("3,00") or a category name or keyword ("transports")."""
    try:
        return await edit_entry(s, user_id, ref, amount=parse_amount(text))
    except errors.CikError as e:
        if e.code != "AMOUNT_NOT_FOUND":
            raise
    entry = await _resolve(s, user_id, ref)
    cats = await _categories(s, user_id)
    chosen = match_category(text, _of_kind(cats, entry.direction))
    if chosen is None:
        raise errors.nothing_to_change()
    return await edit_entry(s, user_id, ref, category_id=chosen.id)


async def delete_entry(s: AsyncSession, user_id: int, ref: EntryRef) -> EntryView:
    """API-07. The entry_change row keeps the old values."""
    entry = await _resolve(s, user_id, ref)
    old = _view(entry, await _categories(s, user_id))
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
    cats = await _categories(s, user_id)
    return [_view(e, cats) for e in rows], total


async def get_summary(s: AsyncSession, user_id: int, month: date) -> Summary | None:
    """API-09: None when the month has no entries (empty state)."""
    rows = await repo.month_totals(s, user_id, *month_bounds(month))
    return _summarize(month, rows, await _categories(s, user_id)) if rows else None


def _summarize(start: date, rows: list[tuple[str, int, Decimal, int]], cats: Categories) -> Summary:
    def by_category(kind: str) -> list[tuple[str, Decimal]]:
        totals = [(cats[c].name, total) for d, c, total, _ in rows if d == kind]
        return sorted(totals, key=lambda item: item[1], reverse=True)

    expense, income = by_category(EXPENSE), by_category(INCOME)
    return Summary(
        start,
        sum((total for _, total in income), Decimal(0)),
        sum((total for _, total in expense), Decimal(0)),
        expense,
        income,
        sum(n for *_, n in rows),
    )


async def export_csv(s: AsyncSession, user_id: int) -> bytes | None:
    """API-14: all entries as standard CSV (UTF-8 with BOM, ",", decimal point).

    None when the user has no entries.
    """
    entries = await repo.all_entries(s, user_id)
    if not entries:
        return None
    cats = await _categories(s, user_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["nr", "datums", "virziens", "summa", "valūta", "kategorija", "avots"])
    for e in entries:
        writer.writerow(
            [
                e.entry_no,
                e.occurred_at.astimezone(RIGA).strftime("%Y-%m-%d %H:%M"),
                _cell("izdevums" if e.direction == "expense" else "ienākums"),
                str(e.amount),
                _cell(e.currency),
                _cell(cats[e.category_id].name),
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
    if not rows:
        return None
    return user.chat_id, _summarize(start.date(), rows, await _categories(s, user_id))
