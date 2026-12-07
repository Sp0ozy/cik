from datetime import datetime
from itertools import count

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.config import RIGA
from cik.data.db import transaction
from cik.model import ModelClient

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=RIGA)
_message_ids = count(1)


async def user(sm: async_sessionmaker[AsyncSession], telegram_user_id: int) -> int:
    async with transaction(sm) as s:
        return await service.register_user(s, telegram_user_id, telegram_user_id)


async def add(
    sm: async_sessionmaker[AsyncSession],
    user_id: int,
    text: str,
    at: datetime = NOW,
    message_id: int | None = None,
    model: ModelClient | None = None,
) -> service.AddResult:
    async with transaction(sm) as s:
        msg = message_id if message_id is not None else next(_message_ids)
        return await service.add_entry(s, user_id, text, at, msg, model)
