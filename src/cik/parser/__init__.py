"""Amount, direction and category from one message (K3 component "Parsētājs").

No network, no database. An ambiguous amount is never guessed (K1 R-03).
"""

import re
import tomllib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from cik import errors
from cik.categories import CATEGORIES

MAX_AMOUNT = Decimal("1000000")
INCOME = "income"

_NUMBER = re.compile(r"^([-+]?)(\d[\d.,]*)(?:€|eur|eiro)?$")
_GROUP_HEAD = re.compile(r"^[-+]?\d{1,3}$")
_GROUPED = re.compile(r"^[-+]?\d{1,3}(\d{3})+$")
_GROUP_TAIL = re.compile(r"^\d{3}(?:[.,]\d{1,2})?(?:€|eur|eiro)?$")
_CURRENCY_WORDS = {"€", "eur", "eiro"}
_STRIP = ".,!?:;\"'„“”()"
_STRIP_NO_SEP = "!?:;\"'„“”()"


def _load_keywords() -> dict[str, str]:
    data = tomllib.loads((Path(__file__).parent / "keywords.toml").read_text(encoding="utf-8"))
    keywords: dict[str, str] = {}
    groups = [(INCOME, data["income"]["words"]), *data["expense"].items()]
    for target, words in groups:
        if target != INCOME and target not in CATEGORIES:
            raise ValueError(f"keywords.toml: unknown category {target}")
        for word in words:
            if word in keywords:
                raise ValueError(f"keywords.toml: duplicate keyword {word}")
            keywords[word] = target
    return keywords


KEYWORDS = _load_keywords()


@dataclass(frozen=True)
class Parsed:
    amount: Decimal
    direction: str  # "expense" | "income"
    category: str | None  # None for an expense means "ask the user"
    source: str | None  # income source, up to 50 characters (FR-02)


def _tokens(text: str) -> list[str]:
    """Split on whitespace and join "1 200" style thousand groups into one token."""
    raw = text.lower().split()
    out: list[str] = []
    for tok in raw:
        prev = out[-1] if out else ""
        joinable = _GROUP_HEAD.match(prev) or _GROUPED.match(prev)
        if out and joinable and _GROUP_TAIL.match(tok):
            out[-1] = prev + tok
        elif prev in ("+", "-") and tok[:1].isdigit():
            out[-1] = prev + tok  # "+ 30" is "+30"
        else:
            out.append(tok)
    return out


def _to_decimal(digits: str) -> Decimal:
    seps = [c for c in digits if c in ".,"]
    if len(seps) > 1:
        raise errors.amount_ambiguous("parser: several separators")
    if seps:
        whole, frac = re.split(r"[.,]", digits)
        if len(frac) > 2:
            # three digits could be thousands ("1.200") or too many decimals: ask, never guess
            raise errors.amount_ambiguous("parser: more than two decimals")
        value = Decimal(f"{whole}.{frac}")
    else:
        value = Decimal(digits)
    return check_amount(value)


def check_amount(value: Decimal) -> Decimal:
    """0 < amount <= 1 000 000 with at most two decimals (FR-01)."""
    if not (0 < value <= MAX_AMOUNT) or value != value.quantize(Decimal("0.01")):
        raise errors.amount_invalid("amount: out of range")
    return value.quantize(Decimal("0.01"))


def _split(text: str) -> tuple[Decimal, str, list[str]]:
    """(amount, its sign "+", "-" or "", the other words)."""
    numbers: list[tuple[str, str]] = []
    words: list[str] = []
    for tok in _tokens(text):
        if re.match(r"^[-+]?[.,]\d", tok.lstrip(_STRIP_NO_SEP)):
            # ",50" could be 0,50 or 50: stripping the separator would guess
            raise errors.amount_ambiguous("parser: leading separator")
        tok = tok.strip(_STRIP)
        m = _NUMBER.match(tok)
        if m and m.group(2)[-1].isdigit():
            numbers.append((m.group(1), m.group(2)))
        elif tok and tok not in _CURRENCY_WORDS:
            words.append(tok)
    if not numbers:
        raise errors.amount_not_found()
    if len(numbers) > 1:
        raise errors.amount_ambiguous("parser: several numbers")
    sign, digits = numbers[0]
    return _to_decimal(digits), sign, words


def parse_amount(text: str) -> Decimal:
    """The single amount in text, ignoring words and sign (used by /limits and edits)."""
    return _split(text)[0]


def category_from_text(text: str) -> str | None:
    """First expense category named or implied by a word in text."""
    for word in text.lower().split():
        target = KEYWORDS.get(word.strip(_STRIP))
        if target and target != INCOME:
            return target
    return None


def parse_message(text: str) -> Parsed:
    """A leading "+" on the amount means income; "-" or no sign leaves it to the keywords."""
    amount, sign, words = _split(text)
    target = next((KEYWORDS[w] for w in words if w in KEYWORDS), None)
    if target == INCOME or sign == "+":
        return Parsed(amount, "income", None, " ".join(words)[:50])
    return Parsed(amount, "expense", target, None)
