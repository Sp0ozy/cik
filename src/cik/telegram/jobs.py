"""Scheduled jobs (DR-09, FR-10): one asyncio task next to polling, no APScheduler.

shortcut: the schedule lives only in memory; if the bot is down at the due time, that run is
skipped until the next one (retention the next night, the summary the next Monday). Store the
last run time in the database if a missed run ever matters.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction
from cik.telegram import texts

SM = async_sessionmaker[AsyncSession]
Send = Callable[[int, str], Awaitable[object]]
log = logging.getLogger("cik")


async def run_retention(sm: SM, now: datetime) -> None:
    async with transaction(sm) as s:
        deleted = await service.purge_expired(s, now)
    log.info("job=retention deleted=%s", deleted)


async def run_weekly(sm: SM, now: datetime, send: Send) -> int:
    """Sends each summary; a failed chat is logged and the rest still get theirs."""
    async with transaction(sm) as s:
        summaries = await service.weekly_summaries(s, now)
    sent = 0
    for chat_id, summary in summaries:
        try:
            await send(chat_id, texts.weekly(summary))
            sent += 1
        except Exception as e:
            log.warning("job=weekly send failed: %s", type(e).__name__)
    log.info("job=weekly sent=%d of %d", sent, len(summaries))
    return sent


async def run_forever(sm: SM, send: Send) -> None:
    after = service.now()
    while True:
        due, job = service.next_run(after)
        await asyncio.sleep(max((due - datetime.now(UTC)).total_seconds(), 0))
        try:
            if job == "retention":
                await run_retention(sm, due)
            else:
                await run_weekly(sm, due, send)
        except Exception as e:
            log.warning("job=%s failed: %s", job, type(e).__name__)
        after = due
