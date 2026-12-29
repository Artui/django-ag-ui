from __future__ import annotations

from typing import Any

import pytest

from tests.agent.replay.decided import DECIDED
from tests.agent.replay.play_pair import play_pair

pytestmark = pytest.mark.django_db(transaction=True)


def _said(message: dict[str, Any]) -> str:
    content = message.get("content")
    if message["role"] == "tool" or message.get("toolCalls"):
        return "result" if message["role"] == "tool" else "call"
    return content if isinstance(content, str) else f"{message['metadata']['m']} [image]"


@pytest.mark.parametrize("name", DECIDED)
async def test_a_resume_stores_what_the_owner_decided(name: str) -> None:
    pair = await play_pair("decided", [*DECIDED].index(name))

    left = {play: [_said(m) for m in pair[play][-1]["thread"]] for play in pair}
    assert left == dict.fromkeys(("killed", "saved"), DECIDED[name][2])
