from dataclasses import asdict, dataclass


@dataclass(eq=False)
class CikError(Exception):
    """The single error type of every service operation (K3, 3.1.).

    detail and field never contain amounts or message text (NFR-07).
    """

    code: str
    status: int
    user_message: str
    detail: str = ""
    field: str | None = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


EXAMPLE = "piemēram: kafija 3,50"


def amount_not_found(detail: str = "parser: no numeric token") -> CikError:
    return CikError(
        "AMOUNT_NOT_FOUND",
        400,
        f"Summa nav atrasta. Ieraksts netika izveidots. Uzraksti summu ar cipariem, {EXAMPLE}",
        detail,
        "text",
    )


def amount_invalid(detail: str) -> CikError:
    return CikError(
        "AMOUNT_INVALID",
        400,
        "Summai jābūt lielākai par 0 un ne lielākai par 1 000 000 EUR.",
        detail,
        "amount",
    )


def amount_ambiguous(detail: str) -> CikError:
    return CikError(
        "AMOUNT_AMBIGUOUS",
        400,
        "Summa nav viennozīmīga, tāpēc ieraksts netika izveidots. "
        "Uzraksti vienu summu ar ne vairāk kā diviem cipariem aiz komata, "
        "piemēram: 1200 vai 3,50",
        detail,
        "text",
    )


def entry_not_found() -> CikError:
    return CikError(
        "ENTRY_NOT_FOUND",
        404,
        "Ieraksts ar šādu numuru nav atrasts. Savus ierakstus redzi: /ieraksti",
        "entry: no such entry_no for user",
        "entry_no",
    )


def category_unknown() -> CikError:
    return CikError(
        "CATEGORY_UNKNOWN",
        400,
        "Tādas kategorijas nav.",
        "category: not the user's, or of the other kind",
        "category_code",
    )


def category_name_invalid(max_len: int) -> CikError:
    return CikError(
        "CATEGORY_NAME_INVALID",
        400,
        f"Kategorijas nosaukumā var būt no 1 līdz {max_len} zīmēm. Uzraksti īsāku.",
        "category: name empty or too long",
        "name",
    )


def too_many_categories(limit: int) -> CikError:
    return CikError(
        "TOO_MANY_CATEGORIES",
        400,
        f"Var izveidot ne vairāk kā {limit} savas kategorijas. "
        "Uzraksti kādas esošās kategorijas nosaukumu.",
        "category: own category limit reached",
        "name",
    )


def nothing_to_change() -> CikError:
    return CikError(
        "NOTHING_TO_CHANGE",
        400,
        "Nav ko mainīt. Uzraksti jauno summu (piemēram: 3,00) "
        "vai kategoriju (piemēram: transports).",
        "edit: no new value",
    )


def user_not_registered() -> CikError:
    return CikError("USER_NOT_REGISTERED", 403, "Vispirms nospied /start.", "user: not registered")


def storage_unavailable(detail: str) -> CikError:
    return CikError(
        "STORAGE_UNAVAILABLE",
        503,
        "Serveris neatbild. Tava ziņa nav pazaudēta — mēģini vēlreiz.",
        detail,
    )


def bad_command(usage: str) -> CikError:
    return CikError("BAD_COMMAND", 400, f"Uzraksti, piemēram: {usage}", "command: bad argument")
