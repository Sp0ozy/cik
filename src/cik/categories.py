"""Closed category list (K1 R-01, K3 2.1.). Ids are fixed: the migration seeds them."""

CATEGORIES: dict[str, str] = {
    "partika": "Pārtika",
    "kafija": "Kafija",
    "transports": "Transports",
    "izklaide": "Izklaide",
    "majoklis": "Mājoklis",
    "veseliba": "Veselība",
    "cits": "Cits",
}

CATEGORY_IDS: dict[str, int] = {code: i for i, code in enumerate(CATEGORIES, start=1)}
CATEGORY_CODES: dict[int, str] = {i: code for code, i in CATEGORY_IDS.items()}
