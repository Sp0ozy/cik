from decimal import Decimal

import pytest

from cik.categories import CATEGORIES
from cik.errors import CikError
from cik.parser import KEYWORDS, Parsed, category_from_text, parse_amount, parse_message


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


def test_direction_and_category() -> None:
    assert parse_message("kafija 3,50").category == "kafija"
    assert parse_message("veikals 73,60").category == "partika"
    income = parse_message("alga 1200")
    assert (income.direction, income.category, income.source) == ("income", None, "alga")
    unknown = parse_message("dāvana 15")
    assert (unknown.direction, unknown.category) == ("expense", None)


@pytest.mark.parametrize(
    ("text", "amount", "source"),
    [
        ("mantu pardosana +30", "30.00", "mantu pardosana"),
        ("mantu pardosana + 30", "30.00", "mantu pardosana"),
        ("+30,50 kaut kas", "30.50", "kaut kas"),
        ("atdeva +1 200", "1200.00", "atdeva"),
        ("kafija +3", "3.00", "kafija"),
    ],
)
def test_plus_sign_means_income(text: str, amount: str, source: str) -> None:
    assert parse_message(text) == Parsed(Decimal(amount), "income", None, source)


@pytest.mark.parametrize("text", ["veikals -30", "veikals - 30"])
def test_minus_sign_stays_expense(text: str) -> None:
    assert parse_message(text) == Parsed(Decimal("30.00"), "expense", "partika", None)


def test_error_detail_has_no_amount_or_text() -> None:
    with pytest.raises(CikError) as e:
        parse_message("kafija 3,505")
    assert "3" not in e.value.detail and "kafija" not in e.value.detail


def test_parse_amount_and_category_from_text() -> None:
    assert parse_amount("600") == Decimal("600.00")
    assert category_from_text("Transports") == "transports"
    assert category_from_text("alga") is None


def test_keyword_file_targets_closed_list() -> None:
    assert set(KEYWORDS.values()) <= set(CATEGORIES) | {"income"}
    for code in CATEGORIES:
        assert code in KEYWORDS.values()
