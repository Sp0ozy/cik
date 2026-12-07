from decimal import Decimal

import pytest

from cik.categories import BUILTIN, EXPENSE, INCOME
from cik.errors import CikError
from cik.parser import KEYWORDS, Choice, match_category, normalize, parse_amount, parse_message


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
