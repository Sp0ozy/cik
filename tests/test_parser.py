from decimal import Decimal

import pytest

from cik.categories import BUILTIN, EXPENSE, INCOME
from cik.errors import CikError
from cik.parser import (
    KEYWORDS,
    Choice,
    learnable_words,
    match_category,
    name_key,
    normalize,
    parse_amount,
    parse_message,
    suggest,
)


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("kafija 3,50", "3.50"),
        ("kafija 3.50", "3.50"),
        ("kafija 3", "3.00"),
        ("alga 1 200", "1200.00"),
        ("alga 1200", "1200.00"),
        ("alga 1 200,50", "1200.50"),
        ("kafija 3,5", "3.50"),
        ("kafija 3,50€", "3.50"),
        ("kafija 3,50 eur", "3.50"),
        ("kafija 3,50.", "3.50"),
        ("+20 dzeramnauda", "20.00"),
        ("1000000", "1000000.00"),
        ("0,01", "0.01"),
    ],
)
def test_amount_formats(text: str, amount: str) -> None:
    parsed = parse_message(text)
    assert parsed.amount == Decimal(amount)
    assert type(parsed.amount) is Decimal


@pytest.mark.parametrize(
    "text",
    [
        "kafija 1.200",
        "kafija 3,505",
        "kafija 1.200,50",
        "kafija 3 un maize 2",
        "3 eiro 50",
        "kafija ,50",
        "kafija .50",
        "kafija (,50)",
        "kafija -,50",
    ],
)
def test_ambiguous_amount_is_not_guessed(text: str) -> None:
    with pytest.raises(CikError) as e:
        parse_message(text)
    assert e.value.code == "AMOUNT_AMBIGUOUS"


@pytest.mark.parametrize("text", ["kafija", "", "   ", "kafija trīs"])
def test_no_amount(text: str) -> None:
    with pytest.raises(CikError) as e:
        parse_message(text)
    assert e.value.code == "AMOUNT_NOT_FOUND"
    assert "kafija 3,50" in e.value.user_message


@pytest.mark.parametrize("text", ["kafija 0", "kafija -0", "kafija 1000000,01", "kafija 0,00"])
def test_out_of_range(text: str) -> None:
    with pytest.raises(CikError) as e:
        parse_message(text)
    assert e.value.code == "AMOUNT_INVALID"


def kind_and_code(text: str) -> tuple[str, str | None]:
    parsed = parse_message(text)
    return parsed.direction, parsed.category


def test_direction_and_category() -> None:
    assert kind_and_code("kafija 3,50") == (EXPENSE, "kafija")
    assert kind_and_code("veikals 73,60") == (EXPENSE, "partika")
    assert kind_and_code("madamei 15") == (EXPENSE, None)
    income = parse_message("alga 1200")
    assert (income.direction, income.category, income.source) == (INCOME, "alga", "alga")


@pytest.mark.parametrize(
    ("text", "code"),
    [("Aptiekā 7", "aptieka"), ("APTIEKA 7", "aptieka"), ("benzins 40", "degviela")],
)
def test_keywords_ignore_case_and_diacritics(text: str, code: str) -> None:
    assert kind_and_code(text) == (EXPENSE, code)


def test_word_in_both_kinds_is_income_only_with_plus() -> None:
    assert kind_and_code("dāvana 15") == (EXPENSE, "davanas")
    assert kind_and_code("dāvana +15") == (INCOME, "davana")
    assert kind_and_code("dzeramnauda 5") == (INCOME, "premija")


@pytest.mark.parametrize(
    ("text", "amount", "code", "source"),
    [
        ("mantu pardosana +30", "30.00", "pardosana", "mantu pardosana"),
        ("mantu pardosana + 30", "30.00", "pardosana", "mantu pardosana"),
        ("+30,50 kaut kas", "30.50", None, "kaut kas"),
        ("atdeva +1 200", "1200.00", "atmaksa", "atdeva"),
        ("kafija +3", "3.00", None, "kafija"),
    ],
)
def test_plus_sign_means_income(text: str, amount: str, code: str | None, source: str) -> None:
    parsed = parse_message(text)
    assert (parsed.amount, parsed.direction, parsed.category, parsed.source) == (
        Decimal(amount),
        INCOME,
        code,
        source,
    )


@pytest.mark.parametrize("text", ["veikals -30", "veikals - 30"])
def test_minus_sign_stays_expense(text: str) -> None:
    parsed = parse_message(text)
    assert (parsed.amount, parsed.direction, parsed.category) == (Decimal("30"), EXPENSE, "partika")


def test_error_detail_has_no_amount_or_text() -> None:
    with pytest.raises(CikError) as e:
        parse_message("kafija 3,505")
    assert "3" not in e.value.detail and "kafija" not in e.value.detail


def test_parse_amount() -> None:
    assert parse_amount("600") == Decimal("600.00")
    assert parse_amount("-600") == Decimal("600.00")


def test_normalize() -> None:
    assert normalize("Restorānā ĢĶĻŅŠŽČŪĪĒ") == "restorana gklnszcuie"


CHOICES = [
    Choice(1, EXPENSE, "restorani", "Restorāni"),
    Choice(2, EXPENSE, "sakari", "Sakari un internets"),
    Choice(3, EXPENSE, None, "Suņu frizieris"),
]


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("restorans", 1),
        ("Restorāni", 1),
        ("restorani.", 1),
        ("sakari  UN internets", 2),
        ("internets", 2),
        ("sunu frizieris", 3),
        ("suņu", None),
        ("frizieris", None),
        ("nekas", None),
    ],
)
def test_match_category_by_name_or_keyword(typed: str, expected: int | None) -> None:
    found = match_category(typed, CHOICES)
    assert (found.id if found else None) == expected


def test_keyword_file_covers_every_builtin_category() -> None:
    for kind, codes in BUILTIN.items():
        assert set(KEYWORDS[kind].values()) == set(codes), kind


def builtins(kind: str) -> list[Choice]:
    return [Choice(i, kind, code, name) for i, (code, name) in enumerate(BUILTIN[kind].items())]


def first_suggestion(text: str, usage: dict[int, int] | None = None) -> str | None:
    parsed = parse_message(text)
    return suggest(parsed.words, builtins(parsed.direction), usage or {})[0].code


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("restorānā 25", "restorani"),
        ("restorans 25", "restorani"),
        ("restorānos 25", "restorani"),
        ("benzins 40", "degviela"),
        ("benzīntanks 40", "degviela"),
        ("aptiekā 7", "aptieka"),
        ("aptiekas 7", "aptieka"),
        ("mantu pardosana +30", "pardosana"),
        ("mantu pārdošanai +30", "pardosana"),
    ],
)
def test_suggestions_put_the_closest_category_first(text: str, code: str) -> None:
    assert first_suggestion(text) == code


def test_suggestions_without_a_match_follow_usage_and_skip_cits() -> None:
    choices = builtins(EXPENSE)
    by_code = {c.code: c.id for c in choices}
    usage = {by_code["sports"]: 9, by_code["auto"]: 3, by_code["cits"]: 50}
    picked = suggest(("qqq",), choices, usage)
    assert [c.code for c in picked[:2]] == ["sports", "auto"]
    assert len(picked) == 5 and "cits" not in [c.code for c in picked]


def test_usage_boost_does_not_beat_a_clear_match() -> None:
    usage = {c.id: 100 for c in builtins(EXPENSE) if c.code == "sports"}
    assert first_suggestion("restorans 25", usage) == "restorani"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("alga -30", EXPENSE),
        ("alga +30", INCOME),
        ("kafija +30", INCOME),
        ("kafija dzeramnauda 5", EXPENSE),
        ("dzeramnauda 5", INCOME),
    ],
)
def test_sign_wins_and_mixed_keywords_stay_expense(text: str, kind: str) -> None:
    assert parse_message(text).direction == kind


def test_only_words_with_three_letters_are_learned() -> None:
    assert learnable_words("--- 123x ab1c a-b abc-- x.y 5") == ["abc--"]


def test_name_key_ignores_case_diacritics_punctuation_and_spaces() -> None:
    assert name_key("  Suņu-FRIZIERIS!! ") == name_key("sunu frizieris") == "sunu frizieris"
    assert name_key("Dental!") == "dental" and name_key("!!!") == ""
