from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _without(name: str) -> Any:
    def change(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [message for message in held if message.get("metadata") != {"m": name}]

    return change


@pytest.mark.parametrize("keep", [1, 2, 3])
async def test_a_prompt_taken_out_after_a_compaction_does_not_bring_an_old_answer_back(
    keep: int,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u1* u2", "draw FAIL")
    await played.run("r2", "r1", "u2* u3", "think A2")
    await played.run("r3", "r2", "u3*", "A3")
    await played.host(_without("u3"))

    await played.run("r4", "r3", "u9", "Done")

    assert played.told() == "u1* u2* A3 u9 Done"


async def test_the_answer_of_a_replaced_prompt_stays_out_when_a_later_prompt_is_taken_out() -> None:
    played = _Played(keep=3)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "draw A1")
    await played.run("r2", "r1", "u2* u3", "A2")
    await played.run("r3", "r2", "u3*", "A3")
    await played.host(_without("u3"))

    await played.run("r4", "r3", "u9", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 A0 u2* A3 u9 Done"


def _without_the_answer(text: str) -> Any:
    def change(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [message for message in held if message.get("content") != text]

    return change


@pytest.mark.parametrize("keep", [1, 3])
@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_an_answer_taken_out_right_ahead_of_an_edited_prompt_stays_out(
    kills: bool, keep: int
) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u3", "A2")
    await played.run("r3", "r2", "u3*", "draw A3 KILLED")
    await played.host(_without_the_answer("A1"))

    await played.run("r4", "r3", "u9", "Done")

    assert played.told() == "u1 A0 u2 u3* r3-c1 =r3-c1 A3 u9 Done"
