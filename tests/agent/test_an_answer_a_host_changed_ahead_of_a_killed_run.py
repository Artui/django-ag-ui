from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _reworded(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m | {"content": "Other"} if m.get("content") == "A1" else m for m in held]


def _put_ahead(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    at = next(at for at, message in enumerate(held) if message.get("content") == "A1")
    return [*held[:at], {"id": "host", "role": "assistant", "content": "Other"}, *held[at:]]


@pytest.mark.parametrize("keep", [None, 2, 4])
@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("change", [_reworded, _put_ahead], ids=["reworded", "put-ahead"])
async def test_a_prompt_posted_again_beside_a_new_one_keeps_the_answer_the_model_read(
    change: Any, kills: bool, keep: int | None
) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(change)
    await played.run("r2", "r1", "u2 u3", "note A2 KILLED")

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 A2 u4 Done"
