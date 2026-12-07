"""python -m cik: migrations, then the bot (long polling) and GET /health in one process."""

import asyncio
import logging
import sys

import uvicorn

from cik import web
from cik.config import Settings
from cik.data.db import make_sessionmaker, migrate
from cik.telegram import bot, jobs


async def serve(settings: Settings) -> None:
    telegram = await bot.connect(settings)
    health = uvicorn.Server(
        uvicorn.Config(web.app, host="127.0.0.1", port=8000, log_level="warning")
    )
    scheduled = jobs.run_forever(make_sessionmaker(settings.database_url), telegram.send_message)
    await asyncio.gather(health.serve(), bot.poll(telegram, settings), scheduled)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # Latvian messages on a Windows console
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings()
    bot.require_token(settings)
    migrate(settings.database_url)
    try:
        asyncio.run(serve(settings))
    except bot.BadTokenError:
        raise SystemExit(bot.BAD_TOKEN) from None


if __name__ == "__main__":
    main()
