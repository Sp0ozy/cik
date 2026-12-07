import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from cik.telegram import bot
from cik.telegram.dialog import Incoming, Reply


class FakeBot:
    async def send_chat_action(self, *args: object) -> None:
        pass

    async def send_message(self, *args: object, **kwargs: object) -> None:
        pass


def message(user_id: int, update_id: int, text: str) -> tuple[Any, Any]:
    msg = SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        bot=FakeBot(),
        chat=SimpleNamespace(id=user_id),
        date=datetime.now(UTC),
        message_id=update_id,
        text=text,
    )
    return msg, SimpleNamespace(update_id=update_id)


async def run(monkeypatch: pytest.MonkeyPatch, users: tuple[int, int]) -> list[str]:
    events: list[str] = []

    async def slow_handle(sm: object, inc: Incoming, model: object) -> list[Reply]:
        events.append(f"start {inc.text}")
        await asyncio.sleep(0.02)
        events.append(f"end {inc.text}")
        return []

    monkeypatch.setattr(bot, "handle", slow_handle)
    calls = [
        bot.on_message(*message(user, n, text), sm=None, model=None)
        for n, (user, text) in enumerate(zip(users, ["nē", "DZĒST"], strict=True), start=1)
    ]
    await asyncio.gather(*calls)
    return events


async def test_one_users_updates_run_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await run(monkeypatch, (5, 5)) == ["start nē", "end nē", "start DZĒST", "end DZĒST"]


async def test_other_users_run_in_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await run(monkeypatch, (6, 7)) == ["start nē", "start DZĒST", "end nē", "end DZĒST"]
