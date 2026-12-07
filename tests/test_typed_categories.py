from datetime import UTC, datetime
from itertools import count

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import service
from cik.data.db import transaction
from cik.data.models import Category, Entry, UserKeyword
from cik.parser import learnable_words
from cik.telegram.dialog import Incoming, Reply, handle

SM = async_sessionmaker[AsyncSession]
TG = 555
_ids = count(1)


async def say(sm: SM, text: str, tg: int = TG) -> Reply:
    uid = next(_ids)
    inc = Incoming(uid, tg, tg, datetime.now(UTC), message_id=uid, text=text)
    return (await handle(sm, inc))[0]


async def press(sm: SM, data: str) -> Reply:
    return (await handle(sm, Incoming(next(_ids), TG, TG, datetime.now(UTC), data=data)))[0]


async def started(sm: SM, tg: int = TG) -> None:
    await say(sm, "/start", tg)


async def last_entry(sm: SM) -> tuple[str, str, str]:
    """(category name, kind, parsed_by) of the newest entry."""
    async with transaction(sm) as s:
        stmt = (
            select(Category.name_lv, Category.kind, Entry.parsed_by)
            .join(Category, Category.id == Entry.category_id)
            .order_by(Entry.id.desc())
            .limit(1)
        )
        name, kind, parsed_by = (await s.execute(stmt)).one()
    return name, kind, parsed_by


async def test_typed_name_matches_a_builtin_ignoring_diacritics(sm: SM) -> None:
    await started(sm)
    asked = await say(sm, "madamei 300")
    assert "uzraksti nosaukumu" in asked.text
    answer = await say(sm, "restorans")
    assert "Cits → Restorāni" in answer.text
    assert (await last_entry(sm))[0] == "Restorāni"


async def test_typed_new_name_creates_an_own_category(sm: SM) -> None:
    await started(sm)
    await say(sm, "x 5")
    answer = await say(sm, "  Suņu   frizieris ")
    assert "Cits → Suņu frizieris" in answer.text
    await say(sm, "y 7")
    assert "→ Suņu frizieris" in (await say(sm, "sunu frizieris")).text
    async with transaction(sm) as s:
        own = (await s.execute(select(Category).where(Category.user_id.is_not(None)))).scalars()
        assert [(c.name_lv, c.kind, c.code) for c in own] == [("Suņu frizieris", "expense", None)]


async def test_own_categories_come_first_in_the_full_list(sm: SM) -> None:
    await started(sm)
    await say(sm, "x 5")
    await say(sm, "Suņu frizieris")
    asked = await say(sm, "zzz 1")
    every = await press(sm, asked.buttons[-1][1][1])
    assert every.buttons[0][0][0] == "Suņu frizieris"


async def test_income_question_takes_income_categories(sm: SM) -> None:
    await started(sm)
    asked = await say(sm, "kaut kas +30")
    assert "Ienākums +30,00 EUR" in asked.text and "Kurai kategorijai" in asked.text
    assert "Cits → Pārdošana" in (await say(sm, "pārdošana")).text
    assert (await last_entry(sm))[:2] == ("Pārdošana", "income")


async def test_message_with_an_amount_is_a_new_entry_and_ends_the_question(sm: SM) -> None:
    await started(sm)
    await say(sm, "madamei 300")
    assert "Saglabāts" in (await say(sm, "kafija 3")).text
    assert (await say(sm, "restorans")).text.startswith("<b>Kļūda:</b> Summa nav atrasta")


async def test_bad_name_keeps_the_question_open(sm: SM) -> None:
    await started(sm)
    await say(sm, "madamei 300")
    too_long = await say(sm, "a" * 31)
    assert "no 1 līdz 30 zīmēm" in too_long.text
    assert "Cits → Restorāni" in (await say(sm, "restorāni")).text


async def test_button_answer_closes_the_question(sm: SM) -> None:
    await started(sm)
    asked = await say(sm, "madamei 300")
    await press(sm, asked.buttons[0][0][1])
    assert (await say(sm, "restorans")).text.startswith("<b>Kļūda:</b> Summa nav atrasta")


async def test_thirty_own_categories_at_most(sm: SM) -> None:
    await started(sm)
    async with transaction(sm) as s:
        uid = await service.get_user_id(s, TG)
        s.add_all(Category(name_lv="k" * n, kind="expense", user_id=uid) for n in range(1, 31))
    await say(sm, "x 5")
    refused = await say(sm, "Suņu frizieris")
    assert "ne vairāk kā 30 savas kategorijas" in refused.text
    assert "Cits → kkk" in (await say(sm, "KKK")).text


async def test_own_categories_are_per_user(sm: SM) -> None:
    await started(sm)
    await started(sm, TG + 1)
    await say(sm, "x 5")
    await say(sm, "Suņu frizieris")
    other = await say(sm, "x 5", TG + 1)
    every = await press_as(sm, TG + 1, other.buttons[-1][1][1])
    assert "Suņu frizieris" not in [label for row in every.buttons for label, _ in row]


async def press_as(sm: SM, tg: int, data: str) -> Reply:
    return (await handle(sm, Incoming(next(_ids), tg, tg, datetime.now(UTC), data=data)))[0]


async def test_answer_is_learned_for_next_time(sm: SM) -> None:
    await started(sm)
    await say(sm, "madamei 300")
    await say(sm, "restorans")
    again = await say(sm, "Madamei 50")
    assert again.buttons == [[("Labot", "edit:2"), ("Dzēst", "del:2")]]
    assert await last_entry(sm) == ("Restorāni", "expense", "user")


async def test_button_answer_and_labot_are_learned(sm: SM) -> None:
    await started(sm)
    asked = await say(sm, "qqq 1")
    await press(sm, asked.buttons[0][0][1])
    learned_name = (await last_entry(sm))[0]
    await say(sm, "qqq 2")
    assert (await last_entry(sm))[0] == learned_name
    await say(sm, "/labot 2 sports")
    await say(sm, "qqq 3")
    assert await last_entry(sm) == ("Sports", "expense", "user")


async def test_nothing_is_learned_without_the_text(sm: SM) -> None:
    await started(sm)
    await say(sm, "kafija 3")
    await say(sm, "/labot 1 sports")
    async with transaction(sm) as s:
        assert (await s.execute(select(UserKeyword))).first() is None


def test_learnable_words() -> None:
    assert learnable_words("Madamei 300 € eur par ūdeni, x1 un") == ["madamei", "par", "udeni"]


async def test_more_makes_its_entry_the_one_a_typed_name_answers(sm: SM) -> None:
    await started(sm)
    expense = await say(sm, "qqq 5")
    await say(sm, "kaut kas +30")
    await press(sm, expense.buttons[-1][1][1])
    assert "Cits → Restorāni" in (await say(sm, "restorans")).text
    async with transaction(sm) as s:
        stmt = (
            select(Entry.entry_no, Category.name_lv, Category.kind)
            .join(Category, Category.id == Entry.category_id)
            .order_by(Entry.entry_no)
        )
        assert (await s.execute(stmt)).all() == [
            (1, "Restorāni", "expense"),
            (2, "Cits", "income"),
        ]
        learned = (await s.execute(select(UserKeyword.word))).scalars().all()
    assert learned == ["qqq"]


async def test_one_word_learns_an_expense_and_an_income_category(sm: SM) -> None:
    await started(sm)
    await say(sm, "acme 10")
    await say(sm, "auto")
    await say(sm, "acme +10")
    await say(sm, "blakusdarbs")
    await say(sm, "acme 5")
    assert await last_entry(sm) == ("Auto", "expense", "user")
    await say(sm, "acme +5")
    assert await last_entry(sm) == ("Blakusdarbs", "income", "user")


async def test_typing_an_own_name_again_reuses_it(sm: SM) -> None:
    await started(sm)
    for amount, typed in [("5", "Dental!"), ("6", "Dental!"), ("7", "  dental ")]:
        await say(sm, f"qqq{amount} {amount}")
        assert "Cits → Dental!" in (await say(sm, typed)).text
    async with transaction(sm) as s:
        own = select(Category.name_lv).where(Category.user_id.is_not(None))
        assert (await s.execute(own)).scalars().all() == ["Dental!"]


async def test_punctuation_only_is_not_a_name(sm: SM) -> None:
    await started(sm)
    await say(sm, "qqq 5")
    assert "no 1 līdz 30 zīmēm" in (await say(sm, "!!!")).text
