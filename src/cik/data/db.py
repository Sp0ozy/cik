from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from cik import errors

MIGRATIONS = Path(__file__).parent / "migrations"


def make_sessionmaker(url: str) -> async_sessionmaker[AsyncSession]:
    # hide_parameters keeps amounts and ids out of exception text (NFR-07)
    engine = create_async_engine(
        url, pool_pre_ping=True, hide_parameters=True, connect_args={"timeout": 5}
    )
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def transaction(sm: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """One update = one transaction; a lost database becomes 503 STORAGE_UNAVAILABLE."""
    try:
        async with sm() as session, session.begin():
            yield session
    except (OSError, OperationalError, InterfaceError) as e:
        raise errors.storage_unavailable(f"db: {type(e).__name__}") from e
    except DBAPIError as e:
        if e.connection_invalidated:
            raise errors.storage_unavailable("db: connection invalidated") from e
        raise


def migrate(url: str) -> None:
    """Apply Alembic migrations up to head. Call outside a running event loop."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["url"] = url
    command.upgrade(cfg, "head")
