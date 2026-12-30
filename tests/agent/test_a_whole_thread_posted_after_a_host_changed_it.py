from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _with_prompt(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [messages[0], {"id": "host", "role": "user", "content": "host"}, *messages[1:]]


def _without_prompt(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return messages[1:]


@pytest.mark.parametrize("change", [_with_prompt, _without_prompt], ids=["added", "deleted"])
@pytest.mark.parametrize("killed", ["", " KILLED"], ids=["saved", "killed"])
async def test_the_notes_of_the_runs_before_stay(change: Any, killed: str) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "send Done")
    await played.host(change)
    await played.run("r1", "r0", "u2", f"send FAIL{killed}")

    await played.run("r2", "r1", "ALL u3", "A2")

    first = "u1 r0-c1 =r0-c1 +r0-c1 Done"
    assert played.told() == f"{first} u2 r1-c1 =r1-c1 +r1-c1 u3 A2"
