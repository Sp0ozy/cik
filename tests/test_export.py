import csv
import io
from datetime import UTC, datetime

from helpers import NOW, add, user
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction
from cik.telegram import texts
from cik.telegram.dialog import Incoming, handle

SM = async_sessionmaker[AsyncSession]


async def export(sm: SM, uid: int) -> bytes | None:
    async with transaction(sm) as s:
        return await service.export_csv(s, uid)


async def test_csv_has_every_entry_for_latvian_excel(sm: SM) -> None:
    a, b = await user(sm, 100), await user(sm, 200)
    await add(sm, a, "veikals 1 234,50")
    await add(sm, a, "alga 900", at=datetime(2026, 7, 1, 21, 30, tzinfo=UTC))
    await add(sm, a, "madamei 15")
    await add(sm, b, "kafija 9")

    data = await export(sm, a)
    assert data is not None and data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert rows == [
        ["nr", "datums", "virziens", "summa", "valūta", "kategorija", "avots"],
        ["1", NOW.strftime("%Y-%m-%d %H:%M"), "izdevums", "1234,50", "EUR", "Pārtika", ""],
        ["2", "2026-07-02 00:30", "ienākums", "900,00", "EUR", "Alga", "alga"],
        ["3", NOW.strftime("%Y-%m-%d %H:%M"), "izdevums", "15,00", "EUR", "Cits", ""],
    ]


async def test_formula_like_text_is_neutralised(sm: SM) -> None:
    uid = await user(sm, 100)
    for text in ["=cmd alga 1", "+x alga 2", "-x alga 3", "@x alga 4", "x=y alga 5"]:
        await add(sm, uid, text)
    data = await export(sm, uid)
    assert data is not None
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert [row[6] for row in rows[1:]] == [
        "'=cmd alga",
        "'+x alga",
        "'-x alga",
        "'@x alga",
        "x=y alga",
    ]
    assert [row[3] for row in rows[1:]] == ["1,00", "2,00", "3,00", "4,00", "5,00"]


async def test_empty_export_sends_no_file(sm: SM) -> None:
    def msg(update_id: int, text: str) -> Incoming:
        return Incoming(update_id, 5, 5, datetime.now(UTC), message_id=update_id, text=text)

    await handle(sm, msg(1, "/start"))
    [empty] = await handle(sm, msg(2, "/eksports"))
    assert (empty.text, empty.document) == (texts.NO_ENTRIES, None)
    await handle(sm, msg(3, "kafija 3,50"))
    [done] = await handle(sm, msg(4, "/eksports"))
    assert done.text == texts.EXPORTED and done.document is not None
    assert done.document.decode("utf-8-sig").count("\r\n") == 2
