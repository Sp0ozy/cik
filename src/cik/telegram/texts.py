"""Bot texts and number/date formatting from K2 (section 3.3., screens S-01..S-20)."""

from datetime import datetime, timedelta
from decimal import Decimal
from html import escape

from cik.config import RIGA
from cik.errors import CikError
from cik.service import EditResult, EntryView, LimitWarning, MyData, Summary

MINUS = "−"
NBSP = " "
MONTHS = [
    "janvāris",
    "februāris",
    "marts",
    "aprīlis",
    "maijs",
    "jūnijs",
    "jūlijs",
    "augusts",
    "septembris",
    "oktobris",
    "novembris",
    "decembris",
]
MONTHS_SHORT = [
    "janv.",
    "febr.",
    "marts",
    "apr.",
    "maijs",
    "jūn.",
    "jūl.",
    "aug.",
    "sept.",
    "okt.",
    "nov.",
    "dec.",
]

START = (
    "<b>Sveiks! Es esmu Cik.</b>\n"
    "Raksti man vienu ziņu par katru pirkumu vai ienākumu, "
    "piemēram: kafija 3,50 vai alga 900.\n"
    "Ko vēl protu: /help"
)
HELP = (
    "<b>Ko Cik prot</b>\n"
    "Ieraksts: vārds un summa, piemēram: kafija 3,50 vai alga 1200\n"
    "+30 = ienākums, piemēram: mantu pārdošana +30\n"
    "Ja Cik jautā kategoriju, vari uzrakstīt arī savu, piemēram: suņu frizieris. "
    "Nākamreiz Cik to atcerēsies.\n"
    "/kopsavilkums: mēneša kopsavilkums\n"
    "/ieraksti: pēdējie ieraksti ar numuriem\n"
    "/labot 36: labot ierakstu pēc numura (/labot last: pēdējo)\n"
    "/limits 600: mēneša tēriņu limits (/limits off: noņemt)\n"
    "/eksports: visi ieraksti CSV failā\n"
    "/modelis: atļaut vai aizliegt Google Gemini minēt kategoriju\n"
    "/mani_dati: ko par tevi glabāju un cik ilgi\n"
    "/dzest_visu: dzēst kontu un visus datus\n"
    "/help: šis teksts"
)
MODEL_EXPLAINED = (
    "Ja Cik neatpazīst vārdu, visu ziņu (līdz 200 zīmēm) kopā ar tavu pašu kategoriju "
    "nosaukumiem var nosūtīt Google Gemini ASV, "
    "lai tas uzmin kategoriju; tas nav obligāti.\n"
    "Bezmaksas plānā Google var izmantot nosūtīto tekstu savu pakalpojumu uzlabošanai, "
    "tāpēc neraksti ziņās personu vārdus vai citas privātas ziņas."
)
CONSENT_QUESTION = f"{MODEL_EXPLAINED}\nMainīt vēlāk: /modelis"
MODEL_OFF = "Valodas modelis šajā serverī nav ieslēgts."
EMPTY_MONTH = (
    "<b>Vēl nav ierakstu</b>\n"
    "Šomēnes vēl nav neviena ieraksta, tāpēc kopsavilkuma vēl nav. "
    "Uzraksti pirmo, piemēram: kafija 3,50"
)
NO_ENTRIES = "<b>Vēl nav ierakstu</b>\nUzraksti pirmo, piemēram: kafija 3,50"
EXPORTED = "<b>Eksports</b>\nVisi tavi ieraksti CSV failā (atveras ar Excel)."
EXPORT_FILENAME = "cik_ieraksti.csv"
UNKNOWN_COMMAND = "Tādu komandu nezinu. Komandas: /help"
DELETE_CANCELLED = "Dzēšana atcelta."
CONFIRM_ACCOUNT_DELETE = (
    "<b>Dzēst visus datus?</b>\n"
    "Tiks neatgriezeniski izdzēsts tavs konts: visi ieraksti, labojumu vēsture, mēneša limits, "
    "saglabātie ziņu teksti un valodas modeļa atļauja.\n"
    "Lai apstiprinātu, uzraksti DZĒST. Jebkura cita atbilde dzēšanu atceļ."
)
ACCOUNT_DELETED = "<b>Konts dzēsts</b>\nVisi tavi dati ir izdzēsti. Lai sāktu no jauna: /start"
ACCOUNT_DELETE_CANCELLED = "Konta dzēšana atcelta. Nekas netika dzēsts."
ALL_CATEGORIES = (
    "<b>Visas kategorijas</b>\n"
    "Izvēlies kategoriju vai uzraksti jaunu nosaukumu: tā kļūs par tavu kategoriju."
)
INTERNAL_ERROR = "<b>Kļūda:</b> kaut kas nogāja greizi. Mēģini vēlreiz."


def number(amount: Decimal) -> str:
    """1 200,00: comma decimals, non-breaking space between thousands."""
    return f"{amount:,.2f}".replace(",", NBSP).replace(".", ",")


def signed(amount: Decimal, direction: str | None) -> str:
    sign = "" if direction is None or amount == 0 else "+" if direction == "income" else MINUS
    return f"{sign}{number(amount)}"


def money(amount: Decimal, direction: str | None = None) -> str:
    return f"{signed(amount, direction)} EUR"


def when(moment: datetime, now: datetime) -> str:
    local, today = moment.astimezone(RIGA), now.astimezone(RIGA).date()
    clock = local.strftime("%H:%M")
    if local.date() == today:
        return f"šodien {clock}"
    if local.date() == today - timedelta(days=1):
        return f"vakar {clock}"
    return f"{local.day}. {MONTHS_SHORT[local.month - 1]} {clock}"


def _word(v: EntryView) -> str:
    return "Izdevums" if v.direction == "expense" else "Ienākums"


def _label(v: EntryView) -> str:
    return escape(v.category)


def _totals(title: str, rows: list[tuple[str, Decimal]], direction: str) -> list[str]:
    if not rows:
        return []
    return [f"<b>{title}</b>", *(f"{escape(n)}: {money(t, direction)}" for n, t in rows)]


def head(v: EntryView) -> str:
    return f"{_word(v)} {money(v.amount, v.direction)}"


def one_line(v: EntryView, now: datetime) -> str:
    return f"{head(v)} · {_label(v)} · {when(v.occurred_at, now)}"


def saved(v: EntryView, needs_category: bool, now: datetime) -> str:
    text = f"<b>Saglabāts</b>\n{head(v)}\n{_label(v)} · {when(v.occurred_at, now)}"
    if not needs_category:
        return text
    return text + "\nKurai kategorijai to pieskaitīt? Izvēlies vai uzraksti nosaukumu."


def edited(r: EditResult, now: datetime) -> str:
    old, new = r.old, r.new
    amount = head(new)
    if old.amount != new.amount:
        amount = (
            f"{_word(new)} {signed(old.amount, old.direction)} → {money(new.amount, new.direction)}"
        )
    label = _label(new)
    if old.category != new.category:
        label = f"{_label(old)} → {_label(new)}"
    return f"<b>Izlabots</b>\n{amount}\n{label} · {when(new.occurred_at, now)}"


def ask_edit(v: EntryView, now: datetime) -> str:
    return (
        f"<b>Ko labot?</b>\n#{v.entry_no} {one_line(v, now)}\n"
        "Uzraksti jauno summu (piemēram: 3,00) vai kategoriju (piemēram: transports)."
    )


def confirm_delete(v: EntryView, now: datetime) -> str:
    return f"<b>Dzēst šo ierakstu?</b>\n{one_line(v, now)}\nDzēsto ierakstu nevarēs atjaunot."


def deleted(v: EntryView, now: datetime) -> str:
    return f"<b>Dzēsts</b>\n{one_line(v, now)}\nKopsavilkumā tas vairs netiek ieskaitīts."


def entries(views: list[EntryView], total: int, page: int, page_size: int, now: datetime) -> str:
    if not views:
        return NO_ENTRIES
    lines = [f"<b>Pēdējie ieraksti ({len(views)} no {total})</b>"]
    for v in views:
        lines += [f"#{v.entry_no} {head(v)}", f"{_label(v)} · {when(v.occurred_at, now)}"]
    lines.append(f"Labot: /labot {views[0].entry_no}")
    if total > page * page_size:
        lines.append(f"Vecāki: /ieraksti {page + 1}")
    return "\n".join(lines)


def summary(s: Summary, now: datetime) -> str:
    month = MONTHS[s.month.month - 1]
    day = now.astimezone(RIGA).day
    period = f"1.–{day}. {month} {s.month.year}" if day > 1 else f"1. {month} {s.month.year}"
    diff = s.difference
    lines = [
        f"<b>Kopsavilkums: {month}</b>",
        period,
        f"Ienākumi: {money(s.income, 'income')}",
        f"Izdevumi: {money(s.expense, 'expense')}",
        f"Starpība: {money(abs(diff), 'income' if diff >= 0 else 'expense')}",
    ]
    lines += _totals("Ienākumi pa kategorijām", s.income_by_category, "income")
    lines += _totals("Izdevumi pa kategorijām", s.by_category, "expense")
    lines.append(f"Ieraksti: {s.count} · saraksts: /ieraksti")
    return "\n".join(lines)


def weekly(s: Summary) -> str:
    end = s.month + timedelta(days=6)
    start = f"{s.month.day}. {MONTHS_SHORT[s.month.month - 1]}"
    diff = s.difference
    lines = [
        "<b>Nedēļas kopsavilkums</b>",
        f"{start}–{end.day}. {MONTHS_SHORT[end.month - 1]}",
        f"Ienākumi: {money(s.income, 'income')}",
        f"Izdevumi: {money(s.expense, 'expense')}",
        f"Starpība: {money(abs(diff), 'income' if diff >= 0 else 'expense')}",
    ]
    lines += _totals("Lielākie ienākumi", s.income_by_category[:3], "income")
    lines += _totals("Visvairāk iztērēts", s.by_category[:3], "expense")
    lines.append("Sīkāk: /kopsavilkums")
    return "\n".join(lines)


def limit_saved(amount: Decimal) -> str:
    return (
        f"<b>Saglabāts</b>\nMēneša limits: {money(amount)}\nBrīdināšu, kad būs iztērēti 80{NBSP}%."
    )


def limit_removed() -> str:
    return "<b>Limits noņemts</b>\nBrīdinājumi vairs nenāks."


def limit_current(amount: Decimal | None) -> str:
    if amount is None:
        return "Limits nav uzlikts. Uzliec, piemēram: /limits 600"
    return f"Mēneša limits: {money(amount)}\nNoņemt: /limits off"


def warning(w: LimitWarning) -> str:
    spent = f"Iztērēti {number(w.spent)} no {number(w.limit)} EUR ({w.percent}{NBSP}%)."
    rest = (
        f"Limits pārsniegts par {money(w.spent - w.limit)}."
        if w.over
        else f"Līdz mēneša beigām paliek {money(w.limit - w.spent)}."
    )
    return f"<blockquote><b>Brīdinājums</b>\n{spent} {rest}</blockquote>"


def model_state(consent: bool | None) -> str:
    state = {True: "atļauts", False: "neatļauts", None: "vēl nav izvēlēts"}[consent]
    return f"<b>Valodas modelis: {state}</b>\n{MODEL_EXPLAINED}"


def consent_saved(consent: bool) -> str:
    if consent:
        return "<b>Saglabāts</b>\nZiņas ar neatpazītu vārdu sūtīšu Google Gemini. Atsaukt: /modelis"
    return "<b>Saglabāts</b>\nGoogle Gemini neko nesūtīšu. Mainīt: /modelis"


def my_data(d: MyData) -> str:
    if d.model_consent is None or d.model_consent_at is None:
        consent = "vēl nav izvēlēts"
    else:
        day = d.model_consent_at.astimezone(RIGA).strftime("%d.%m.%Y")
        consent = f"{'jā' if d.model_consent else 'nē'} (izvēlēts {day})"
    limit = money(d.limit) if d.limit is not None else "nav"
    return (
        "<b>Mani dati</b>\n"
        "Par tevi glabāju:\n"
        f"Ieraksti: {d.entries}\n"
        f"Ierakstu labojumi un dzēšanas: {d.changes}\n"
        f"Saglabātie ziņu teksti: {d.texts}\n"
        f"Tavas kategorijas: {d.own_categories}\n"
        f"Iemācītie vārdi: {d.learned_words}\n"
        f"Mēneša limits: {limit}\n"
        f"Google Gemini atļauja: {consent}\n"
        "<b>Cik ilgi glabāju</b>\n"
        "Ierakstus un to labojumus: 24 mēnešus.\n"
        "Ziņu tekstus: 30 dienas.\n"
        "Pārējo: līdz konta dzēšanai ar /dzest_visu.\n"
        "<b>Ko neprasu</b>\n"
        "Tavu vārdu, lietotājvārdu, tālruņa numuru un e-pastu. Ja tos ieraksti ziņā, "
        "ziņas teksts var tikt saglabāts uz 30 dienām."
    )


MAX_TEXT = 4096  # Telegram message limit (NFR-08)


def _cut_note(hidden: int) -> str:
    return f"Teksts ir pārāk garš. Nav parādītas rindas: {hidden}."


def fit(text: str, limit: int = MAX_TEXT) -> str:
    """Cuts a too-long text at a line boundary and says how many lines were left out.

    shortcut: a cut inside a multi-line HTML tag (blockquote) would leave it unclosed; only
    short replies use one today, close open tags here if a long reply ever does.
    """
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    room, kept, size = limit - len(_cut_note(len(lines))), [], 0
    for line in lines:
        if size + len(line) + 1 > room:
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join([*kept, _cut_note(len(lines) - len(kept))])


def error(e: CikError) -> str:
    return f"<b>Kļūda:</b> {escape(e.user_message)}"
