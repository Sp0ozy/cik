import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from google.genai import errors
from helpers import NOW, add, user
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik import model, service
from cik.config import Settings
from cik.data.db import transaction
from cik.data.models import AppUser, Category, Entry, UserKeyword
from cik.telegram import texts
from cik.telegram.dialog import CONSENT_BUTTONS, Incoming, handle

SM = async_sessionmaker[AsyncSession]
UNKNOWN = "boulings 12"
DOG = "Suņu frizieris"
ALLOWED = {"veseliba": "Veselība", "transports": "Transports", "degviela": "Degviela"}


class FakeModel:
    def __init__(self, answer: str = '{"category": "izklaide"}', delay: float = 0) -> None:
        self.answer, self.delay, self.calls = answer, delay, list[str]()
        self.instructions, self.allowed = list[str](), list[list[str]]()

    async def generate(self, text: str, instruction: str, allowed: list[str]) -> str:
        self.calls.append(text)
        self.instructions.append(instruction)
        self.allowed.append(allowed)
        await asyncio.sleep(self.delay)
        return self.answer


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "now", lambda: NOW)


async def consenting_user(sm: SM, consent: bool | None = True) -> int:
    uid = await user(sm, 100)
    if consent is not None:
        async with transaction(sm) as s:
            await service.set_model_consent(s, uid, consent)
    return uid


async def parsed_by(sm: SM, uid: int, entry_no: int) -> str:
    async with transaction(sm) as s:
        stmt = select(Entry.parsed_by).where(Entry.user_id == uid, Entry.entry_no == entry_no)
        return (await s.execute(stmt)).scalar_one()


async def test_model_picks_the_category(sm: SM) -> None:
    uid, fake = await consenting_user(sm), FakeModel()
    r = await add(sm, uid, UNKNOWN, model=fake)
    assert (r.entry.category, r.needs_category) == ("Izklaide", False)
    assert await parsed_by(sm, uid, 1) == "model"
    assert fake.calls == [UNKNOWN]


async def test_known_word_and_income_never_reach_the_model(sm: SM) -> None:
    uid, fake = await consenting_user(sm), FakeModel()
    await add(sm, uid, "kafija 3,50", model=fake)
    await add(sm, uid, "alga 900", model=fake)
    assert fake.calls == []


async def test_only_200_characters_are_sent(sm: SM) -> None:
    uid, fake = await consenting_user(sm), FakeModel()
    await add(sm, uid, "x" * 300 + " 5", model=fake)
    assert fake.calls == ["x" * 200]


@pytest.mark.parametrize(
    "answer", ['{"category": "Kafija"}', '{"category": "cits"}', "not json", "{}"]
)
async def test_invalid_or_cits_answer_falls_back(sm: SM, answer: str) -> None:
    uid = await consenting_user(sm)
    r = await add(sm, uid, UNKNOWN, model=FakeModel(answer))
    assert (r.entry.category, r.needs_category) == ("Cits", True)
    assert await parsed_by(sm, uid, 1) == "parser"


async def test_timeout_falls_back_and_logs_no_text(
    sm: SM, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(model, "TIMEOUT", 0.01)
    uid = await consenting_user(sm)
    with caplog.at_level(logging.DEBUG):
        r = await add(sm, uid, UNKNOWN, model=FakeModel(delay=1))
    assert (r.entry.category, r.needs_category) == ("Cits", True)
    assert "TimeoutError" in caplog.text
    assert "boulings" not in caplog.text and "izklaide" not in caplog.text


@pytest.mark.parametrize("consent", [None, False])
async def test_no_consent_no_call(sm: SM, consent: bool | None) -> None:
    uid, fake = await consenting_user(sm, consent), FakeModel()
    r = await add(sm, uid, UNKNOWN, model=fake)
    assert fake.calls == [] and r.needs_category


async def test_daily_limit_resets_next_riga_day(sm: SM, monkeypatch: pytest.MonkeyPatch) -> None:
    uid, fake = await consenting_user(sm), FakeModel()
    async with transaction(sm) as s:
        stmt = update(AppUser).where(AppUser.id == uid)
        await s.execute(stmt.values(model_calls_day=NOW.date(), model_calls_n=49))
    assert not (await add(sm, uid, UNKNOWN, model=fake)).needs_category
    assert (await add(sm, uid, UNKNOWN, model=fake)).needs_category
    assert len(fake.calls) == 1

    monkeypatch.setattr(service, "now", lambda: NOW + timedelta(days=1))
    assert not (await add(sm, uid, UNKNOWN, model=fake)).needs_category
    async with transaction(sm) as s:
        u = await s.get(AppUser, uid)
    assert u is not None and (u.model_calls_day, u.model_calls_n) == (NOW.date() + timedelta(1), 1)


class FakeModels:
    """Stands in for genai's aio.models: each name answers or raises a given error code."""

    def __init__(self, outcomes: dict[str, int | str]) -> None:
        self.outcomes, self.tried = outcomes, list[str]()

    async def generate_content(self, model: str, contents: str, config: object) -> SimpleNamespace:
        self.tried.append(model)
        outcome = self.outcomes[model]
        if isinstance(outcome, int):
            raise errors.APIError(outcome, {"error": {"code": outcome, "message": "x"}})
        return SimpleNamespace(text=outcome)


def gemini_with(outcomes: dict[str, int | str]) -> tuple[model.Gemini, FakeModels]:
    g, fake = model.Gemini("key", list(outcomes)), FakeModels(outcomes)
    g._client = SimpleNamespace(aio=SimpleNamespace(models=fake))  # type: ignore[assignment]
    return g, fake


async def test_busy_or_retired_models_fall_through_to_the_next() -> None:
    g, fake = gemini_with({"a": 503, "b": 429, "c": 404, "d": '{"category": "veseliba"}'})
    assert await model.guess_category(g, "aptieka 7,20", "expense", ALLOWED) == "veseliba"
    assert fake.tried == ["a", "b", "c", "d"]


async def test_first_model_answers_and_others_are_not_called() -> None:
    g, fake = gemini_with({"a": '{"category": "transports"}', "b": 503})
    assert await model.guess_category(g, "benzins 40", "expense", ALLOWED) == "transports"
    assert fake.tried == ["a"]


async def test_all_models_failing_gives_none() -> None:
    g, _ = gemini_with({"a": 503, "b": 429})
    assert await model.guess_category(g, "x 1", "expense", ALLOWED) is None


def test_models_list_from_settings() -> None:
    g = model.from_settings(Settings(gemini_api_key="k", gemini_models=" a , b ,"))
    assert isinstance(g, model.Gemini) and g._models == ["a", "b"]
    assert model.from_settings(Settings(gemini_api_key="k", gemini_models=" ")) is None


def msg(update_id: int, text: str | None = None, data: str | None = None) -> Incoming:
    return Incoming(update_id, 7, 7, datetime.now(UTC), message_id=update_id, text=text, data=data)


async def test_start_asks_consent_once_and_modelis_toggles(sm: SM) -> None:
    fake = FakeModel()
    first = await handle(sm, msg(1, "/start"), fake)
    assert first[1].text == texts.CONSENT_QUESTION and first[1].buttons == CONSENT_BUTTONS
    assert "Saglabāts" in (await handle(sm, msg(2, data="consent:yes"), fake))[0].text
    assert len(await handle(sm, msg(3, "/start"), fake)) == 1
    state = (await handle(sm, msg(4, "/modelis"), fake))[0]
    assert "atļauts" in state.text and state.buttons == CONSENT_BUTTONS
    await handle(sm, msg(5, data="consent:no"), fake)
    assert "neatļauts" in (await handle(sm, msg(6, "/modelis"), fake))[0].text
    async with transaction(sm) as s:
        u = (await s.execute(select(AppUser))).scalar_one()
    assert u.model_consent is False and u.model_consent_at is not None


async def test_without_api_key_bot_behaves_as_before(sm: SM) -> None:
    assert len(await handle(sm, msg(1, "/start"))) == 1
    assert (await handle(sm, msg(2, "/modelis")))[0].text == texts.MODEL_OFF
    assert model.from_settings(Settings(gemini_api_key=" ")) is None


async def test_model_chooses_among_the_kind_with_own_categories_by_name(sm: SM) -> None:
    uid = await consenting_user(sm)
    async with transaction(sm) as s:
        s.add(Category(name_lv=DOG, kind="expense", user_id=uid))
    fake = FakeModel(json.dumps({"category": DOG}))
    r = await add(sm, uid, "Bobim matu griezums 30", model=fake)
    assert (r.entry.category, r.needs_category) == (DOG, False)
    assert DOG in fake.allowed[0] and "partika" in fake.allowed[0]
    assert "alga" not in fake.allowed[0] and "expense" in fake.instructions[0]
    async with transaction(sm) as s:
        assert (await s.execute(select(UserKeyword))).first() is None


async def test_income_without_a_category_goes_to_the_model(sm: SM) -> None:
    uid, fake = await consenting_user(sm), FakeModel('{"category": "pardosana"}')
    r = await add(sm, uid, "vecais velo +80", model=fake)
    assert (r.entry.direction, r.entry.category, r.needs_category) == (
        "income",
        "Pārdošana",
        False,
    )
    assert await parsed_by(sm, uid, 1) == "model"
    assert "alga" in fake.allowed[0] and "partika" not in fake.allowed[0]


async def test_answer_of_the_other_kind_is_rejected(sm: SM) -> None:
    uid = await consenting_user(sm)
    r = await add(sm, uid, UNKNOWN, model=FakeModel('{"category": "alga"}'))
    assert (r.entry.category, r.needs_category) == ("Cits", True)


async def test_fallback_chain_logs_names_and_codes_only(caplog: pytest.LogCaptureFixture) -> None:
    g, _ = gemini_with({"a": 503, "b": 429, "c": '{"category": "degviela"}'})
    with caplog.at_level(logging.INFO, logger="cik"):
        assert await model.guess_category(g, "benzins 40", "expense", ALLOWED) == "degviela"
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [
        "model a skipped: APIError 503",
        "model b skipped: APIError 429",
        "model c answered",
    ]
    assert "benzins" not in caplog.text and "degviela" not in caplog.text
