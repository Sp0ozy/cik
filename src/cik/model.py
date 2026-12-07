"""Model client (K3 component "Modeļa klients"): a category from Gemini (FR-05).

Sends at most MAX_CHARS of the message and the allowed category list, nothing else. Never logs
the text or the answer (NFR-07); the fallback chain logs only model names and error codes.
"""

import asyncio
import json
import logging
from typing import Protocol

from google import genai
from google.genai import errors, types

from cik.config import Settings

MAX_CHARS = 200
TIMEOUT = 5.0  # NFR-02
INSTRUCTION = (
    "Classify a short Latvian {kind} note into exactly one category. Allowed answers, each "
    "followed by its Latvian name in brackets: {allowed}. Answer 'cits' if none fits. "
    "Answer only with JSON."
)

log = logging.getLogger("cik")


class ModelClient(Protocol):
    async def generate(self, text: str, instruction: str, allowed: list[str]) -> str: ...


class Gemini:
    def __init__(self, api_key: str, models: list[str]) -> None:
        self._client = genai.Client(api_key=api_key)
        self._models = models

    async def generate(self, text: str, instruction: str, allowed: list[str]) -> str:
        """Tries each model in order, skipping a busy (503), over-quota (429) or gone (404) one."""
        config = types.GenerateContentConfig(
            system_instruction=instruction,
            response_mime_type="application/json",
            response_schema=types.Schema(
                type=types.Type.OBJECT,
                properties={"category": types.Schema(type=types.Type.STRING, enum=allowed)},
                required=["category"],
            ),
        )
        for name in self._models[:-1]:
            try:
                return await self._call(name, text, config)
            except errors.APIError as e:
                log.info("model %s skipped: %s %s", name, type(e).__name__, e.code)
        return await self._call(self._models[-1], text, config)

    async def _call(self, name: str, text: str, config: types.GenerateContentConfig) -> str:
        response = await self._client.aio.models.generate_content(
            model=name, contents=text, config=config
        )
        log.info("model %s answered", name)
        return response.text or ""


def from_settings(settings: Settings) -> ModelClient | None:
    """None when GEMINI_API_KEY is empty: the bot then works without the model."""
    key = settings.gemini_api_key.strip()
    models = [m.strip() for m in settings.gemini_models.split(",") if m.strip()]
    return Gemini(key, models) if key and models else None


async def guess_category(
    client: ModelClient, text: str, kind: str, allowed: dict[str, str]
) -> str | None:
    """One of the allowed answers (built-in codes, own category names), or None on any error,
    timeout or an answer outside the list. allowed maps each answer to its display name."""
    instruction = INSTRUCTION.format(
        kind=kind, allowed=", ".join(f"{a} ({name})" for a, name in allowed.items())
    )
    try:
        raw = await asyncio.wait_for(
            client.generate(text[:MAX_CHARS], instruction, list(allowed)), TIMEOUT
        )
        answer = json.loads(raw)["category"]
    except Exception as e:
        log.warning("model call failed: %s", type(e).__name__)
        return None
    if not isinstance(answer, str) or answer not in allowed:
        log.warning("model answer not in the allowed list")
        return None
    return answer
