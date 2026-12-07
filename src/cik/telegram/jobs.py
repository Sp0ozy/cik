"""Scheduled jobs (DR-09, FR-10): two asyncio loops next to polling, no APScheduler.

shortcut: the schedule lives only in memory; if the bot is down at the due time, that run is
skipped until the next one (retention the next night, the summary the next Monday). Store the
last run time in the database if a missed run ever matters.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import partial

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
    """Each summary is computed and sent in one transaction that locks the user row, so an
    account deleted during the run gets nothing. A failed chat does not stop the others."""
    async with transaction(sm) as s:
        user_ids = await service.weekly_recipients(s, now)
    sent = 0
    for user_id in user_ids:
        try:
            async with transaction(sm) as s:
                item = await service.weekly_summary(s, user_id, now)
                if item is not None:
                    await send(item[0], texts.weekly(item[1]))
                    sent += 1
        except Exception as e:
            log.warning("job=weekly send failed: %s", type(e).__name__)
    log.info("job=weekly sent=%d of %d", sent, len(user_ids))
    return sent


async def _every(
    next_due: Callable[[datetime], datetime],
    job: Callable[[datetime], Awaitable[object]],
    name: str,
) -> None:
    after = service.now()
    while True:
        due = next_due(after)
        await asyncio.sleep(max((due - datetime.now(UTC)).total_seconds(), 0))
        try:
            await job(due)
        except Exception as e:
            log.warning("job=%s failed: %s", name, type(e).__name__)
        after = due


async def run_forever(sm: SM, send: Send) -> None:
    """Independent loops, so a slow weekly send never delays the nightly retention."""
    await asyncio.gather(
        _every(service.next_retention, partial(run_retention, sm), "retention"),
        _every(service.next_weekly, partial(run_weekly, sm, send=send), "weekly"),
    )
