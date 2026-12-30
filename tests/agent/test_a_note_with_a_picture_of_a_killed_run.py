from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import BinaryContent, RunContext

from tests.agent.replay import play
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("killed", ["", " KILLED"], ids=["saved", "killed"])
@pytest.mark.parametrize("texts", [["look"], []], ids=["text", "no-text"])
@pytest.mark.parametrize("first", [True, False], ids=["picture-first", "picture-last"])
async def test_it_is_stored_once_and_never_as_a_prompt_of_the_user(
    monkeypatch: pytest.MonkeyPatch, first: bool, texts: list[str], killed: str
) -> None:
    def send(ctx: RunContext[Any]) -> str:
        picture = BinaryContent(data=b"a picture", media_type="image/png")
        ctx.enqueue(*([picture, *texts] if first else [*texts, picture]))
        return "sent"

    monkeypatch.setitem(play._TOOLS, "send", send)
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", f"send A1{killed}")

    await played.run("r2", "r1", "u3", "A2")

    roles = [message["role"] for message in played.thread]
    note = ["activity"] * len(texts)
    turn = ["user", "assistant"]
    assert roles == [*turn, "user", "assistant", "tool", *note, "assistant", *turn]
