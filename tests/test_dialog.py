import logging
from datetime import UTC, datetime
from itertools import count

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.data.db import make_sessionmaker
from cik.telegram import texts
from cik.telegram.dialog import Incoming, Reply, handle

SM = async_sessionmaker[AsyncSession]
TG_ID = 987654321
_ids = count(1)


def msg(text: str, update_id: int | None = None) -> Incoming:
    uid = update_id or next(_ids)
    return Incoming(uid, TG_ID, TG_ID, datetime.now(UTC), message_id=uid, text=text)


def press(data: str) -> Incoming:
    return Incoming(next(_ids), TG_ID, TG_ID, datetime.now(UTC), data=data)


async def test_core_flow_texts(sm: SM) -> None:
    assert "Vispirms nospied /start" in (await handle(sm, msg("kafija 3,50")))[0].text
    assert "Sveiks" in (await handle(sm, msg("/start")))[0].text
    assert "Vēl nav ierakstu" in (await handle(sm, msg("/kopsavilkums")))[0].text

    saved = (await handle(sm, msg("kafija 3,50")))[0]
    assert saved.text.startswith("<b>Saglabāts</b>\nIzdevums −3,50 EUR\nKafija · šodien")
    assert saved.buttons == [[("Labot", "edit:1"), ("Dzēst", "del:1")]]

    income = (await handle(sm, msg("alga 1200")))[0]
    assert "Ienākums +1 200,00 EUR\nAlga" in income.text

    asked = (await handle(sm, msg("madamei 15")))[0]
    assert "Cits · šodien" in asked.text and "Kurai kategorijai" in asked.text
    assert [len(row) for row in asked.buttons] == [3, 2, 2]
    assert asked.buttons[-1] == [("Cits", "keep:3"), ("Vairāk…", "more:3")]
    every = (await handle(sm, press("more:3")))[0]
    labels = [label for row in every.buttons for label, _ in row]
    assert every.text == texts.ALL_CATEGORIES and len(labels) == 25 and "Cits" not in labels
    assert all(len(row) == 3 for row in every.buttons[:-1])
    izklaide = next(d for row in every.buttons for label, d in row if label == "Izklaide")
    changed = (await handle(sm, press(izklaide)))[0]
    assert "Cits → Izklaide" in changed.text

    summary = (await handle(sm, msg("/kopsavilkums")))[0].text
    assert "Ienākumi: +1 200,00 EUR" in summary
    assert "Izdevumi: −18,50 EUR" in summary
    assert "Starpība: +1 181,50 EUR" in summary

    assert "Ko labot?" in (await handle(sm, msg("/labot 1")))[0].text
    assert "Izdevums −3,50 → −3,00 EUR" in (await handle(sm, msg("3")))[0].text

    assert "Dzēst šo ierakstu?" in (await handle(sm, press("del:1")))[0].text
    assert "Dzēsts" in (await handle(sm, press("delok:1")))[0].text
    again = (await handle(sm, press("delok:1")))[0].text
    assert again.startswith("<b>Kļūda:</b> Ieraksts ar šādu numuru nav atrasts")


async def test_limit_warning_and_errors(sm: SM) -> None:
    await handle(sm, msg("/start"))
    assert "Mēneša limits: 600,00 EUR" in (await handle(sm, msg("/limits 600")))[0].text
    await handle(sm, msg("veikals 412,40"))
    replies = await handle(sm, msg("veikals 73,60"))
    assert len(replies) == 2
    assert "Iztērēti 486,00 no 600,00 EUR (81 %)" in replies[1].text
    assert "paliek 114,00 EUR" in replies[1].text
    no_amount = (await handle(sm, msg("kafija")))[0].text
    assert no_amount.startswith("<b>Kļūda:</b> Summa nav atrasta")


async def test_failed_edit_keeps_waiting_for_the_same_entry(sm: SM) -> None:
    await handle(sm, msg("/start"))
    await handle(sm, msg("kafija 3,50"))
    await handle(sm, msg("/labot 1"))
    assert "Nav ko mainīt" in (await handle(sm, msg("nezinu")))[0].text
    assert "−3,50 → −3,00 EUR" in (await handle(sm, msg("3")))[0].text
    listing = (await handle(sm, msg("/ieraksti")))[0].text
    assert "(1 no 1)" in listing


async def test_duplicate_update_is_ignored(sm: SM) -> None:
    await handle(sm, msg("/start"))
    assert await handle(sm, msg("kafija 1", update_id=999_001))
    assert await handle(sm, msg("kafija 1", update_id=999_001)) == []


async def test_storage_unavailable_offers_retry() -> None:
    dead = make_sessionmaker("postgresql+asyncpg://cik:cik@127.0.0.1:1/cik")
    replies = await handle(dead, msg("/kopsavilkums"))
    assert replies == [
        Reply(
            "<b>Kļūda:</b> Serveris neatbild. Tava ziņa nav pazaudēta — mēģini vēlreiz.",
            [[("Mēģināt vēlreiz", "sum")]],
        )
    ]
    await dead.kw["bind"].dispose()


@pytest.mark.parametrize("secret", ["3,50", "kafija", str(TG_ID)])
async def test_logs_have_no_amounts_text_or_telegram_ids(
    sm: SM, caplog: pytest.LogCaptureFixture, secret: str
) -> None:
    with caplog.at_level(logging.DEBUG):
        await handle(sm, msg("/start"))
        await handle(sm, msg("kafija 3,50"))
        await handle(sm, msg("kafija 3,505"))
        await handle(sm, msg("/kopsavilkums"))
    assert caplog.records
    assert secret not in caplog.text
