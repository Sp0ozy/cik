from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.telegram import texts
from cik.telegram.dialog import Incoming, handle

LONG = "\n".join(f"rinda {i}: kafija 3,50 EUR" for i in range(1, 501))


def test_short_text_is_unchanged() -> None:
    assert texts.fit("kafija 3,50") == "kafija 3,50"
    assert texts.fit("x" * texts.MAX_TEXT) == "x" * texts.MAX_TEXT


def test_long_text_is_cut_at_a_line_with_a_note() -> None:
    out = texts.fit(LONG)
    assert len(out) <= texts.MAX_TEXT
    *shown, note = out.split("\n")
    assert shown == LONG.split("\n")[: len(shown)]
    assert note == f"Teksts ir pārāk garš. Nav parādītas rindas: {500 - len(shown)}."


async def test_every_reply_fits(
    sm: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(texts, "HELP", LONG)
    [reply] = await handle(sm, Incoming(1, 5, 5, datetime.now(UTC), text="/help"))
    assert len(reply.text) <= texts.MAX_TEXT
    assert reply.text.endswith(".") and "Nav parādītas rindas" in reply.text
