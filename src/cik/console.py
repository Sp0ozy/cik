"""Local test mode: type lines as a fake Telegram user, through the same dialog and service.

Plain line = message. "@data" = press the button with that callback data (shown after "→").
"""

import asyncio
import html
import re
import sys
import time
from datetime import UTC, datetime

from cik.config import Settings
from cik.data.db import make_sessionmaker, migrate
from cik.model import from_settings
from cik.telegram import texts
from cik.telegram.dialog import Incoming, Reply, handle

CONSOLE_USER_ID = 1
INTRO = 'Cik konsole. Raksti ziņu (piemēram: kafija 3,50) vai "@poga". Iziet: Ctrl+Z/Ctrl+D.'


def render(reply: Reply) -> str:
    text = html.unescape(re.sub(r"</?(b|blockquote)>", "", reply.text))
    lines = [f"  {line}" for line in text.splitlines()]
    if reply.document is not None:
        lines.append(f"  [{texts.EXPORT_FILENAME}, {len(reply.document)} B]")
    if reply.buttons:
        lines.append("  " + "  ".join(f"[{t} → @{d}]" for row in reply.buttons for t, d in row))
    return "\n".join(lines)


async def main() -> None:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    settings = Settings()
    sm = make_sessionmaker(settings.database_url)
    model = from_settings(settings)
    update_id = int(time.time() * 1000)  # unique across runs, so processed_update keeps them all
    echo = not sys.stdin.isatty()
    print(INTRO)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        if echo:
            print(f"> {line}")
        update_id += 1
        data = line[1:] if line.startswith("@") else None
        if data is None:
            print("  (typing…)")
        inc = Incoming(
            update_id,
            CONSOLE_USER_ID,
            CONSOLE_USER_ID,
            datetime.now(UTC),
            message_id=update_id,
            text=None if data else line,
            data=data,
        )
        for reply in await handle(sm, inc, model):
            print(render(reply))
    await sm.kw["bind"].dispose()


if __name__ == "__main__":
    migrate(Settings().database_url)
    asyncio.run(main())
