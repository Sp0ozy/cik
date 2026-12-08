"""aiogram 3 adapter: long polling, typing action, buttons. All logic lives in dialog."""

import asyncio
import logging
from datetime import UTC, datetime

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramNotFound, TelegramUnauthorizedError
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from aiogram.utils.token import TokenValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.config import Settings
from cik.data.db import make_sessionmaker
from cik.model import ModelClient, from_settings
from cik.telegram import texts
from cik.telegram.dialog import Incoming, Reply, handle

NO_TOKEN = (
    "TELEGRAM_BOT_TOKEN nav iestatīts. Ieraksti bota marķieri failā .env "
    "(paraugs: .env.example). Bez Telegram var izmēģināt: python -m cik.console"
)
BAD_TOKEN = "TELEGRAM_BOT_TOKEN ir nederīgs: Telegram to nepieņem. Pārbaudi to failā .env."

COMMANDS = [
    BotCommand(command="kopsavilkums", description="Mēneša kopsavilkums"),
    BotCommand(command="ieraksti", description="Pēdējie ieraksti ar numuriem"),
    BotCommand(command="labot", description="Labot ierakstu pēc numura"),
    BotCommand(command="limits", description="Mēneša tēriņu limits"),
    BotCommand(command="eksports", description="Visi ieraksti CSV failā"),
    BotCommand(command="modelis", description="Google Gemini atļauja"),
    BotCommand(command="mani_dati", description="Ko Cik par tevi glabā"),
    BotCommand(command="dzest_visu", description="Dzēst kontu un visus datus"),
    BotCommand(command="help", description="Ko Cik prot un kā rakstīt"),
]

SM = async_sessionmaker[AsyncSession]
log = logging.getLogger("cik")


class BadTokenError(Exception):
    pass


def require_token(settings: Settings) -> str:
    if not settings.telegram_bot_token.strip():
        raise SystemExit(NO_TOKEN)
    return settings.telegram_bot_token.strip()


def _markup(reply: Reply) -> InlineKeyboardMarkup | None:
    if not reply.buttons:
        return None
    rows = [
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in reply.buttons
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send(bot: Bot, chat_id: int, replies: list[Reply]) -> None:
    """The update is already committed: a failed send is logged, never raised."""
    for reply in replies:
        try:
            if reply.document is not None:
                doc = BufferedInputFile(reply.document, texts.EXPORT_FILENAME)
                await bot.send_document(chat_id, doc, caption=reply.text)
                continue
            await bot.send_message(chat_id, reply.text, reply_markup=_markup(reply))
        except TelegramAPIError as e:
            log.warning("send_message failed: %s", type(e).__name__)


# shortcut: one small lock per user who ever wrote, never removed; prune idle locks (or use a
# bounded cache) when there are many users.
_user_locks: dict[int, asyncio.Lock] = {}


def user_lock(telegram_user_id: int) -> asyncio.Lock:
    """aiogram runs updates as parallel tasks; one user's updates must still run in order."""
    return _user_locks.setdefault(telegram_user_id, asyncio.Lock())


async def on_message(
    message: Message, event_update: Update, sm: SM, model: ModelClient | None
) -> None:
    if message.from_user is None or message.bot is None:
        return
    async with user_lock(message.from_user.id):
        try:
            await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        except TelegramAPIError as e:
            log.debug("send_chat_action failed: %s", type(e).__name__)
        inc = Incoming(
            update_id=event_update.update_id,
            telegram_user_id=message.from_user.id,
            chat_id=message.chat.id,
            occurred_at=message.date,
            message_id=message.message_id,
            text=message.text,
        )
        await _send(message.bot, message.chat.id, await handle(sm, inc, model))


async def on_button(
    callback: CallbackQuery, event_update: Update, sm: SM, model: ModelClient | None
) -> None:
    if callback.bot is None:
        return
    async with user_lock(callback.from_user.id):
        chat_id = callback.message.chat.id if callback.message else callback.from_user.id
        inc = Incoming(
            update_id=event_update.update_id,
            telegram_user_id=callback.from_user.id,
            chat_id=chat_id,
            occurred_at=datetime.now(UTC),
            data=callback.data or "",
        )
        replies = await handle(sm, inc, model)
        try:
            await callback.answer()
            # buttons are removed after use so they cannot be pressed twice (K2, 3.2.)
            if isinstance(callback.message, Message):
                await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError as e:
            log.debug("button cleanup failed: %s", type(e).__name__)
        await _send(callback.bot, chat_id, replies)


async def connect(settings: Settings) -> Bot:
    """Check the token with Telegram before anything else starts."""
    try:
        bot = Bot(require_token(settings), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    except TokenValidationError:
        raise BadTokenError from None
    try:
        await bot.set_my_commands(COMMANDS)
    except (TelegramUnauthorizedError, TelegramNotFound):
        await bot.session.close()
        raise BadTokenError from None
    return bot


async def poll(bot: Bot, settings: Settings) -> None:
    dp = Dispatcher(sm=make_sessionmaker(settings.database_url), model=from_settings(settings))
    # private chats only: groups get no reply, and chat_id == user id keeps message ids per user
    dp.message.register(on_message, F.text, F.chat.type == "private")
    dp.callback_query.register(on_button, F.message.chat.type == "private")
    await dp.start_polling(bot, handle_signals=False)
