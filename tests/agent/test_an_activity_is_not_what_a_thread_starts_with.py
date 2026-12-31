from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)

_CARD = {"id": "card", "role": "activity", "activityType": "chart", "content": {"of": "host"}}


def _with_a_card(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_CARD, *held]


async def test_a_killed_run_stores_its_edit_of_a_first_prompt_behind_an_activity() -> None:
    played = _Played(logs=False)
    await played.run("r0", None, "u1", "A0")
    await played.host(_with_a_card)

    await played.run("r1", None, "u1*", "note A1 KILLED")

    held = (await played._player._stored())["thread"]
    assert [message["content"] for message in held if message["role"] == "user"] == ["u1 edited"]
