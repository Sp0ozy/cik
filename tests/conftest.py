import os
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cik.data.db import MIGRATIONS, make_sessionmaker
from cik.telegram import dialog

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://cik:cik@127.0.0.1:5433/cik_test"
)
# TRUNCATE ... CASCADE would also empty category (it references app_user) and lose the
# built-ins, so users are deleted and their rows go by ON DELETE CASCADE.
RESET = [
    "DELETE FROM app_user",
    "DELETE FROM processed_update",
    "ALTER SEQUENCE app_user_id_seq RESTART",
    "ALTER SEQUENCE entry_id_seq RESTART",
    "ALTER SEQUENCE entry_change_id_seq RESTART",
]


@pytest.fixture(scope="session", autouse=True)
def schema() -> Iterator[None]:
    """Rebuild the test database from the real migrations once per run."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["url"] = TEST_DATABASE_URL
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


@pytest.fixture
async def sm() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = make_sessionmaker(TEST_DATABASE_URL)
    async with maker() as s, s.begin():
        for statement in RESET:
            await s.execute(text(statement))
    yield maker
    await maker.kw["bind"].dispose()


@pytest.fixture(autouse=True)
def no_pending_questions() -> None:
    """The dialog keeps open questions in memory; each test starts without any."""
    dialog._pending_edit.clear()
    dialog._pending_deletion.clear()
    dialog._pending_category.clear()
