"""Turns one incoming message or button press into service calls and K2 replies.

Transport-neutral, so the aiogram bot and the console runner share it. No business rules here.
"""

import logging
import time
from dataclasses import dataclass, field, replace
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import errors, service
from cik.config import RIGA
from cik.data.db import transaction
from cik.errors import CikError
from cik.model import ModelClient
from cik.parser import Choice, has_amount, parse_amount
from cik.service import EntryId
from cik.telegram import texts

log = logging.getLogger("cik")

Buttons = list[list[tuple[str, str]]]  # rows of (label, callback_data)
CONSENT_BUTTONS: Buttons = [[("Atļaut", "consent:yes"), ("Neatļaut", "consent:no")]]

# shortcut: in-memory and per-process; lost on restart. Move to the database if the bot
# ever runs as more than one process.
_pending_edit: dict[int, int] = {}
_pending_deletion: set[int] = set()  # same shortcut as _pending_edit
# entry id whose category question is open; same shortcut as _pending_edit
_pending_category: dict[int, int] = {}
DELETE_CONFIRM_WORDS = ("dzēst", "dzest")


@dataclass(frozen=True)
class Incoming:
    update_id: int
    telegram_user_id: int
    chat_id: int
    occurred_at: datetime
    message_id: int = 0
    text: str | None = None
    data: str | None = None


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: Buttons = field(default_factory=list)
    document: bytes | None = None  # sent as a file named texts.EXPORT_FILENAME


@dataclass
class _Ctx:
    op: str = "none"
    user_id: int | None = None


async def handle(
    sm: async_sessionmaker[AsyncSession], inc: Incoming, model: ModelClient | None = None
) -> list[Reply]:
    """One update, one transaction. Logs carry no amounts, text or Telegram ids (NFR-07)."""
    started, ctx, code = time.monotonic(), _Ctx(), "OK"
    try:
        async with transaction(sm) as s:
            if await service.claim_update(s, inc.update_id):
                replies = await _route(s, inc, ctx, model)
            else:
                ctx.op, replies = "duplicate_update", []
    except CikError as e:
        e.request_id, code = f"upd-{inc.update_id}", e.code
        retry = [[("Mēģināt vēlreiz", "sum")]] if e.status == 503 and _is_summary(inc) else []
        replies = [Reply(texts.error(e), retry)]
    except Exception as e:  # never let a raw error (with values) reach the user or the log
        code, replies = f"INTERNAL:{type(e).__name__}", [Reply(texts.INTERNAL_ERROR)]
    ms = int((time.monotonic() - started) * 1000)
    log.info(
        "request_id=upd-%d user=%s op=%s code=%s ms=%d",
        inc.update_id,
        ctx.user_id,
        ctx.op,
        code,
        ms,
    )
    return [replace(r, text=texts.fit(r.text)) for r in replies]


def _is_summary(inc: Incoming) -> bool:
    """Known before any database access, so a 503 can still offer the retry button."""
    if inc.data is not None:
        return inc.data == "sum"
    first = (inc.text or "").strip().split(" ")[0]
    return first.split("@")[0].lower() == "/kopsavilkums"


# entry buttons carry the internal entry id: numbers restart after an account is deleted
def _entry_buttons(entry_id: int) -> Buttons:
    return [[("Labot", f"edit:{entry_id}"), ("Dzēst", f"del:{entry_id}")]]


def _choice_buttons(entry_id: int, choices: list[Choice]) -> Buttons:
    rows = [choices[i : i + 3] for i in range(0, len(choices), 3)]
    return [[(c.name, f"cat:{entry_id}:{c.id}") for c in row] for row in rows]


def _category_buttons(entry_id: int, suggestions: list[Choice]) -> Buttons:
    more = [("Cits", f"keep:{entry_id}"), ("Vairāk…", f"more:{entry_id}")]
    return [*_choice_buttons(entry_id, suggestions), more]


def _with_warning(main: Reply, warning: service.LimitWarning | None) -> list[Reply]:
    if warning is None:
        return [main]
    return [main, Reply(texts.warning(warning), [[("Skatīt kopsavilkumu", "sum")]])]


def _edited(r: service.EditResult, now: datetime) -> list[Reply]:
    main = Reply(texts.edited(r, now), [[("Dzēst", f"del:{r.new.id}")]])
    return _with_warning(main, r.limit_warning)


def _int(value: str, usage: str) -> int:
    if not value.isdigit():
        raise errors.bad_command(usage)
    return int(value)


async def _summary(s: AsyncSession, uid: int, now: datetime, ctx: _Ctx) -> list[Reply]:
    ctx.op = "get_summary"
    result = await service.get_summary(s, uid, service.month_of(now))
    return [Reply(texts.summary(result, now) if result else texts.EMPTY_MONTH)]


async def _route(
    s: AsyncSession, inc: Incoming, ctx: _Ctx, model: ModelClient | None
) -> list[Reply]:
    now = datetime.now(RIGA)
    if inc.data is not None:
        return await _button(s, inc, inc.data, ctx, now)
    text = (inc.text or "").strip()
    pending = _pending_edit.pop(inc.telegram_user_id, None)
    asked = _pending_category.pop(inc.telegram_user_id, None)
    cmd, _, arg = text.partition(" ") if text.startswith("/") else ("", "", "")
    cmd, arg = cmd.split("@")[0].lower(), arg.strip()

    if inc.telegram_user_id in _pending_deletion:
        _pending_deletion.discard(inc.telegram_user_id)
        uid = ctx.user_id = await service.get_user_id(s, inc.telegram_user_id)
        if text.casefold() not in DELETE_CONFIRM_WORDS:
            ctx.op = "cancel"
            return [Reply(texts.ACCOUNT_DELETE_CANCELLED)]
        ctx.op = "delete_account"
        await service.delete_account(s, uid)
        return [Reply(texts.ACCOUNT_DELETED)]
    if cmd == "/start":
        ctx.op = "register_user"
        uid = ctx.user_id = await service.register_user(s, inc.telegram_user_id, inc.chat_id)
        if model is None or await service.get_model_consent(s, uid) is not None:
            return [Reply(texts.START)]
        return [Reply(texts.START), Reply(texts.CONSENT_QUESTION, CONSENT_BUTTONS)]
    if cmd == "/help":
        ctx.op = "help"
        return [Reply(texts.HELP)]

    uid = ctx.user_id = await service.get_user_id(s, inc.telegram_user_id)
    if cmd == "/kopsavilkums":
        return await _summary(s, uid, now, ctx)
    if cmd == "/ieraksti":
        ctx.op = "list_entries"
        page = _int(arg, "/ieraksti 2") if arg else 1
        views, total = await service.list_entries(s, uid, page)
        return [Reply(texts.entries(views, total, page, service.PAGE_SIZE, now))]
    if cmd == "/labot":
        ref_text, _, value = arg.partition(" ")
        ref: service.EntryRef = (
            "last" if ref_text in ("", "last") else _int(ref_text, "/labot 36 vai /labot last")
        )
        if value.strip():
            ctx.op = "edit_entry"
            return _edited(await service.edit_entry_from_text(s, uid, ref, value), now)
        ctx.op = "get_entry"
        v = await service.get_entry(s, uid, ref)
        _pending_edit[inc.telegram_user_id] = v.entry_no
        return [Reply(texts.ask_edit(v, now), [[("Dzēst", f"del:{v.id}")]])]
    if cmd == "/limits":
        ctx.op = "set_limit"
        if not arg:
            return [Reply(texts.limit_current(await service.get_limit(s, uid)))]
        if arg.lower() == "off":
            await service.set_limit(s, uid, None)
            return [Reply(texts.limit_removed())]
        amount = parse_amount(arg)
        await service.set_limit(s, uid, amount)
        return [Reply(texts.limit_saved(amount))]
    if cmd == "/eksports":
        ctx.op = "export_csv"
        data = await service.export_csv(s, uid)
        return [Reply(texts.EXPORTED, document=data) if data else Reply(texts.NO_ENTRIES)]
    if cmd == "/mani_dati":
        ctx.op = "get_my_data"
        return [Reply(texts.my_data(await service.get_my_data(s, uid)))]
    if cmd == "/dzest_visu":
        ctx.op = "request_deletion"
        _pending_deletion.add(inc.telegram_user_id)
        return [Reply(texts.CONFIRM_ACCOUNT_DELETE)]
    if cmd == "/modelis":
        ctx.op = "get_model_consent"
        if model is None:
            return [Reply(texts.MODEL_OFF)]
        consent = await service.get_model_consent(s, uid)
        return [Reply(texts.model_state(consent), CONSENT_BUTTONS)]
    if cmd:
        ctx.op = "unknown_command"
        return [Reply(texts.UNKNOWN_COMMAND)]

    if pending is not None:
        ctx.op = "edit_entry"
        try:
            return _edited(await service.edit_entry_from_text(s, uid, pending, text), now)
        except CikError as e:
            # keep waiting, so a retry edits the same entry instead of adding a new one
            if e.code != "ENTRY_NOT_FOUND":
                _pending_edit[inc.telegram_user_id] = pending
            raise
    if asked is not None and not has_amount(text):
        ctx.op = "set_category"
        try:
            return _edited(await service.set_category_by_name(s, uid, EntryId(asked), text), now)
        except CikError as e:
            if e.code != "ENTRY_NOT_FOUND":
                _pending_category[inc.telegram_user_id] = asked
            raise
    ctx.op = "add_entry"
    r = await service.add_entry(s, uid, text, inc.occurred_at, inc.message_id, model)
    if r.needs_category:
        _pending_category[inc.telegram_user_id] = r.entry.id
    buttons = (
        _category_buttons(r.entry.id, r.suggestions)
        if r.needs_category
        else _entry_buttons(r.entry.id)
    )
    main = Reply(texts.saved(r.entry, r.needs_category, now), buttons)
    return _with_warning(main, r.limit_warning)


async def _button(
    s: AsyncSession, inc: Incoming, data: str, ctx: _Ctx, now: datetime
) -> list[Reply]:
    uid = ctx.user_id = await service.get_user_id(s, inc.telegram_user_id)
    action, *args = data.split(":")
    if action == "sum":
        return await _summary(s, uid, now, ctx)
    if action == "cancel":
        ctx.op = "cancel"
        return [Reply(texts.DELETE_CANCELLED)]
    if action == "consent" and args in (["yes"], ["no"]):
        ctx.op = "set_model_consent"
        consent = args == ["yes"]
        await service.set_model_consent(s, uid, consent)
        return [Reply(texts.consent_saved(consent))]
    if not args or not args[0].isdigit():
        raise errors.bad_command("/help")  # callback_data is client input: never trust it
    ref = EntryId(int(args[0]))
    if action in ("cat", "keep") and _pending_category.get(inc.telegram_user_id) == ref.id:
        del _pending_category[inc.telegram_user_id]
    if action == "edit":
        ctx.op = "get_entry"
        v = await service.get_entry(s, uid, ref)
        _pending_edit[inc.telegram_user_id] = v.entry_no
        return [Reply(texts.ask_edit(v, now), [[("Dzēst", f"del:{v.id}")]])]
    if action == "del":
        ctx.op = "get_entry"
        v = await service.get_entry(s, uid, ref)
        return [
            Reply(
                texts.confirm_delete(v, now),
                [[("Jā, dzēst", f"delok:{v.id}"), ("Atcelt", "cancel")]],
            )
        ]
    if action == "delok":
        ctx.op = "delete_entry"
        return [Reply(texts.deleted(await service.delete_entry(s, uid, ref), now))]
    if action == "more":
        ctx.op = "category_choices"
        choices = await service.category_choices(s, uid, ref)
        _pending_category[inc.telegram_user_id] = ref.id  # a typed name now answers this entry
        return [Reply(texts.ALL_CATEGORIES, _choice_buttons(ref.id, choices))]
    if action == "cat" and len(args) == 2 and args[1].isdigit():
        ctx.op = "set_category"
        return _edited(await service.set_category(s, uid, ref, int(args[1])), now)
    ctx.op = "keep_category" if action == "keep" else "unknown_button"
    return []
