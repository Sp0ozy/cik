"""Model client (K3 component "Modeļa klients"): an expense category from Gemini (FR-05).

Sends at most MAX_CHARS of the message, nothing else. Never logs the text or the answer (NFR-07).
"""

import asyncio
import logging
from enum import StrEnum
from typing import Protocol

from google import genai
from google.genai import types
from pydantic import BaseModel

from cik.categories import CATEGORIES
from cik.config import Settings

MAX_CHARS = 200
TIMEOUT = 5.0  # NFR-02
INSTRUCTION = (
    "Classify a short Latvian expense note into one spending category: "
    "partika (groceries, food), kafija (coffee, cafe), transports (transport, fuel, taxi), "
    "izklaide (entertainment, hobbies), majoklis (rent, utilities, home), "
    "veseliba (health, pharmacy, doctor), cits (anything else). Answer only with JSON."
)

CategoryCode = StrEnum("CategoryCode", {code: code for code in CATEGORIES})
log = logging.getLogger("cik")


class Guess(BaseModel):
    category: CategoryCode  # R-01: anything outside the closed list fails validation


class ModelClient(Protocol):
    async def generate(self, text: str) -> str: ...


class Gemini:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._config = types.GenerateContentConfig(
            system_instruction=INSTRUCTION,
            response_mime_type="application/json",
            response_schema=Guess,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
        )

    async def generate(self, text: str) -> str:
        response = await self._client.aio.models.generate_content(
            model=self._model, contents=text, config=self._config
        )
        return response.text or ""


def from_settings(settings: Settings) -> ModelClient | None:
    """None when GEMINI_API_KEY is empty: the bot then works without the model."""
    key = settings.gemini_api_key.strip()
    return Gemini(key, settings.gemini_model) if key else None


async def guess_category(client: ModelClient, text: str) -> str | None:
    """A closed category code, or None on any error, timeout or invalid answer."""
    try:
        raw = await asyncio.wait_for(client.generate(text[:MAX_CHARS]), TIMEOUT)
        return Guess.model_validate_json(raw).category.value
    except Exception as e:
        log.warning("model call failed: %s", type(e).__name__)
        return None
