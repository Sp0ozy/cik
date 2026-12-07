"""Model client (K3 component "Modeļa klients"): an expense category from Gemini (FR-05).

Sends at most MAX_CHARS of the message, nothing else. Never logs the text or the answer (NFR-07).
"""

import asyncio
import logging
from enum import StrEnum
from typing import Protocol

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from cik.categories import BUILTIN, EXPENSE
from cik.config import Settings

MAX_CHARS = 200
TIMEOUT = 5.0  # NFR-02
INSTRUCTION = (
    "Classify a short Latvian expense note into one spending category: "
    "partika (groceries, food), kafija (coffee, cafe), transports (transport, fuel, taxi), "
    "izklaide (entertainment, hobbies), majoklis (rent, utilities, home), "
    "veseliba (health, pharmacy, doctor), cits (anything else). Answer only with JSON."
)

CategoryCode = StrEnum("CategoryCode", {code: code for code in BUILTIN[EXPENSE]})
log = logging.getLogger("cik")


class Guess(BaseModel):
    category: CategoryCode  # R-01: anything outside the closed list fails validation


class ModelClient(Protocol):
    async def generate(self, text: str) -> str: ...


class Gemini:
    def __init__(self, api_key: str, models: list[str]) -> None:
        self._client = genai.Client(api_key=api_key)
        self._models = models
        self._config = types.GenerateContentConfig(
            system_instruction=INSTRUCTION,
            response_mime_type="application/json",
            response_schema=Guess,
        )

    async def generate(self, text: str) -> str:
        """Tries each model in order, skipping a busy (503), over-quota (429) or gone (404) one."""
        for name in self._models[:-1]:
            try:
                return await self._call(name, text)
            except errors.APIError as e:
                log.info("model %s failed: %s %s", name, type(e).__name__, e.code)
        return await self._call(self._models[-1], text)

    async def _call(self, name: str, text: str) -> str:
        response = await self._client.aio.models.generate_content(
            model=name, contents=text, config=self._config
        )
        return response.text or ""


def from_settings(settings: Settings) -> ModelClient | None:
    """None when GEMINI_API_KEY is empty: the bot then works without the model."""
    key = settings.gemini_api_key.strip()
    models = [m.strip() for m in settings.gemini_models.split(",") if m.strip()]
    return Gemini(key, models) if key and models else None


async def guess_category(client: ModelClient, text: str) -> str | None:
    """A closed category code, or None on any error, timeout or invalid answer."""
    try:
        raw = await asyncio.wait_for(client.generate(text[:MAX_CHARS]), TIMEOUT)
        return Guess.model_validate_json(raw).category.value
    except Exception as e:
        log.warning("model call failed: %s", type(e).__name__)
        return None
