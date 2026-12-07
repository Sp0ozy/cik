"""HTTP side: only GET /health (K3 API-02). The webhook endpoint is not built (polling)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text

from cik.config import Settings
from cik.data.db import make_sessionmaker, transaction
from cik.errors import CikError


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.sm = make_sessionmaker(Settings().database_url)
    yield
    await app.state.sm.kw["bind"].dispose()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health() -> JSONResponse:
    try:
        async with transaction(app.state.sm) as s:
            await s.execute(text("SELECT 1"))
    except CikError:
        body = {"status": "error", "db": "unavailable", "code": "DB_UNAVAILABLE"}
        return JSONResponse(body, status_code=503)
    return JSONResponse({"status": "ok", "db": "ok"})
