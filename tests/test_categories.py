import pytest
from helpers import user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.categories import BUILTIN
from cik.data.db import transaction
from cik.data.models import Category

SM = async_sessionmaker[AsyncSession]


async def test_database_has_exactly_the_builtin_categories(sm: SM) -> None:
    async with transaction(sm) as s:
        rows = (await s.execute(select(Category).where(Category.user_id.is_(None)))).scalars()
        seeded: dict[str, dict[str, str]] = {}
        for c in rows:
            assert c.code is not None
            seeded.setdefault(c.kind, {})[c.code] = c.name_lv
    assert seeded == BUILTIN


async def test_own_category_names_are_unique_per_user_and_kind(sm: SM) -> None:
    a, b = await user(sm, 1), await user(sm, 2)
    async with transaction(sm) as s:
        s.add_all(
            [
                Category(name_lv="Suņi", kind="expense", user_id=a),
                Category(name_lv="Suņi", kind="income", user_id=a),
                Category(name_lv="Suņi", kind="expense", user_id=b),
            ]
        )
    with pytest.raises(IntegrityError):
        async with transaction(sm) as s:
            s.add(Category(name_lv="SUŅI", kind="expense", user_id=a))
