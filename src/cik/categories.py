"""Built-in categories (K3 2.1.), two kinds. Codes are ASCII and fixed: migration 0004 seeds
the same list, and tests/test_categories.py checks that the database matches it.

Users can also add their own categories (the user's decision; K1 R-01 had a closed list).
"""

EXPENSE = "expense"
INCOME = "income"
OTHER = "cits"

BUILTIN: dict[str, dict[str, str]] = {
    EXPENSE: {
        "partika": "Pārtika",
        "kafija": "Kafija",
        "restorani": "Restorāni",
        "transports": "Transports",
        "degviela": "Degviela",
        "auto": "Auto",
        "majoklis": "Mājoklis",
        "komunalie": "Komunālie maksājumi",
        "sakari": "Sakari un internets",
        "veseliba": "Veselība",
        "aptieka": "Aptieka",
        "skaistums": "Skaistums un kopšana",
        "apgerbs": "Apģērbs un apavi",
        "majsaimnieciba": "Mājsaimniecība",
        "elektronika": "Elektronika",
        "izklaide": "Izklaide",
        "sports": "Sports",
        "celojumi": "Ceļojumi",
        "izglitiba": "Izglītība",
        "davanas": "Dāvanas",
        "majdzivnieki": "Mājdzīvnieki",
        "berni": "Bērni",
        "abonementi": "Abonementi",
        "nodokli": "Nodokļi un maksas",
        "ziedojumi": "Ziedojumi",
        OTHER: "Cits",
    },
    INCOME: {
        "alga": "Alga",
        "premija": "Prēmija",
        "pardosana": "Pārdošana",
        "davana": "Dāvana",
        "atmaksa": "Atmaksa",
        "investicijas": "Procenti un investīcijas",
        "stipendija": "Stipendija",
        "pabalsts": "Pabalsts",
        "ires_ienakumi": "Īres ienākumi",
        "blakusdarbs": "Blakusdarbs",
        OTHER: "Cits",
    },
}
