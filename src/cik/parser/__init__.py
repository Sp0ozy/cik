"""Amount, direction and category from one message (K3 component "Parsētājs").

No network, no database. An ambiguous amount is never guessed (K1 R-03).
"""

import re
import tomllib
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from cik import errors
from cik.categories import BUILTIN, EXPENSE, INCOME, OTHER

MAX_AMOUNT = Decimal("1000000")
SUGGESTIONS = 5
USAGE_BOOST = 0.1  # added to the most-used category's score, less to the others

_NUMBER = re.compile(r"^([-+]?)(\d[\d.,]*)(?:€|eur|eiro)?$")
_GROUP_HEAD = re.compile(r"^[-+]?\d{1,3}$")
_GROUPED = re.compile(r"^[-+]?\d{1,3}(\d{3})+$")
_GROUP_TAIL = re.compile(r"^\d{3}(?:[.,]\d{1,2})?(?:€|eur|eiro)?$")
_CURRENCY_WORDS = {"€", "eur", "eiro"}
_STRIP = ".,!?:;\"'„“”()"
_STRIP_NO_SEP = "!?:;\"'„“”()"


def normalize(text: str) -> str:
    """Lowercase without diacritics: "Restorānā" -> "restorana"."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _load_keywords() -> dict[str, dict[str, str]]:
    """{kind: {normalized word: category code}}."""
    data = tomllib.loads((Path(__file__).parent / "keywords.toml").read_text(encoding="utf-8"))
    keywords: dict[str, dict[str, str]] = {}
    for kind, codes in BUILTIN.items():
        table = keywords[kind] = {}
        for code, words in data[kind].items():
            if code not in codes:
                raise ValueError(f"keywords.toml: unknown {kind} category {code}")
            for word in map(normalize, words):
                if word in table:
                    raise ValueError(f"keywords.toml: duplicate {kind} keyword {word}")
                table[word] = code
    return keywords


KEYWORDS = _load_keywords()


@dataclass(frozen=True)
class Parsed:
    amount: Decimal
    direction: str  # "expense" | "income"
    category: str | None  # built-in code of that kind; None means "ask the user"
    source: str | None  # income source, up to 50 characters (FR-02)
    words: tuple[str, ...]  # the other words, normalized


@dataclass(frozen=True)
class Choice:
    """A category the user can pick: built-in (with a code) or the user's own (code None)."""

    id: int
    kind: str
    code: str | None
    name: str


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


def match_category(text: str, choices: list[Choice]) -> Choice | None:
    """The category typed as text: its name or one of its keywords, ignoring case and
    diacritics ("restorans" -> Restorāni)."""
    key = name_key(text)
    named = next((c for c in choices if name_key(c.name) == key), None)
    if named is not None:
        return named
    typed = normalize(" ".join(text.strip(_STRIP).split()))
    return next((c for c in choices if c.code and KEYWORDS[c.kind].get(typed) == c.code), None)


def name_key(name: str) -> str:
    """What makes two category names the same: no case, diacritics, punctuation or extra
    spaces ("Dental!" = "dental")."""
    return " ".join(re.sub(r"[^\w\s]|_", " ", normalize(name)).split())


def parse_message(text: str) -> Parsed:
    """A sign on the amount decides: "+" income, "-" expense. Without a sign it is income only
    when an income keyword matches and no expense keyword does."""
    amount, sign, raw = _split(text)
    words = tuple(map(normalize, raw))
    if sign:
        income = sign == "+"
    else:
        income = any(w in KEYWORDS[INCOME] for w in words) and not any(
            w in KEYWORDS[EXPENSE] for w in words
        )
    kind = INCOME if income else EXPENSE
    code = next((KEYWORDS[kind][w] for w in words if w in KEYWORDS[kind]), None)
    return Parsed(amount, kind, code, " ".join(raw)[:50] if income else None, words)


def _trigrams(word: str) -> set[str]:
    padded = f" {word} "
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of the two words' character trigrams, 0..1."""
    ta, tb = _trigrams(a), _trigrams(b)
    return len(ta & tb) / len(ta | tb)


def _terms(c: Choice) -> list[str]:
    """Words that describe a category: its name and, for a built-in, its keywords."""
    keywords = [w for w, code in KEYWORDS[c.kind].items() if c.code and code == c.code]
    return [*normalize(c.name).split(), *keywords]


def suggest(words: tuple[str, ...], choices: list[Choice], usage: dict[int, int]) -> list[Choice]:
    """The SUGGESTIONS best categories for the message words, "cits" left out.

    Score: the best trigram similarity between a message word and a category term, plus up to
    USAGE_BOOST for how often the user picked the category (usage: entries per category id).
    Ties keep the order of choices.
    """
    candidates = [c for c in choices if c.code != OTHER]
    top = max((usage.get(c.id, 0) for c in candidates), default=0)

    def score(c: Choice) -> float:
        best = max((similarity(w, t) for w in words for t in _terms(c)), default=0.0)
        return best + (USAGE_BOOST * usage.get(c.id, 0) / top if top else 0.0)

    return sorted(candidates, key=score, reverse=True)[:SUGGESTIONS]


def has_amount(text: str) -> bool:
    """False only when text has no number at all, so it can be a category name."""
    try:
        _split(text)
    except errors.CikError as e:
        return e.code != "AMOUNT_NOT_FOUND"
    return True


def learnable_words(text: str) -> list[str]:
    """Normalized words of a message worth remembering: at least 3 letters, no digits."""
    words = {normalize(t.strip(_STRIP)) for t in text.split()}
    return sorted(
        w
        for w in words
        if sum(c.isalpha() for c in w) >= 3 and w not in _CURRENCY_WORDS and not re.search(r"\d", w)
    )
