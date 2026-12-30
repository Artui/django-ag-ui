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


@pytest.mark.parametrize("keep", [None, 1, 2])
async def test_a_prompt_that_comes_back_does_not_come_after_its_answer(keep: int | None) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "think A0")
    await played.run("r1", "r0", "u1*", "draw A1")
    await played.host(_without("u1"))

    await played.run("r2", "r1", "u2", "Done")

    assert played.told() in ("u1* r1-c1 =r1-c1 A1 u2 Done", "r1-c1 =r1-c1 A1 u2 Done")


async def test_a_prompt_that_an_edit_replaced_stays_out_when_the_edit_is_sent_again() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2 u3", "A1")
    await played.run("r2", "r1", "u2*", "A2")

    await played.run("r3", "r2", "u2*", "Done")

    assert played.told() == "u1 A0 u2* Done"


async def test_a_prompt_taken_out_and_then_sent_again_follows_the_answer_the_host_left() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u1* u2", "A1")
    await played.host(_without("u2"))

    await played.run("r2", "r1", "u2* u3", "Done")

    assert played.told() == "u1* A1 u2* u3 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_an_answer_taken_out_of_a_thread_that_is_read_whole_stays_out_and_doubles_no_call(
    kills: bool,
) -> None:
    played = _Played(kills=kills)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(_without_the_answer("A0"))
    await played.run("r2", "r1", "u2*", "A2 KILLED")

    await played.run("r3", "r2", "u9", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 u2* A2 u9 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_prompt_taken_out_of_a_whole_thread_stays_out_and_doubles_no_reasoning(
    kills: bool,
) -> None:
    played = _Played(kills=kills)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "think A1")
    await played.host(_without("u2"))
    await played.run("r2", "r1", "u3", "A2 KILLED")

    await played.run("r3", "r2", "u9", "Done")

    assert played.told() == "u1 A0 thought A1 u3 A2 u9 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_prompt_taken_out_before_a_run_that_was_then_killed_stays_out(kills: bool) -> None:
    played = _Played(kills=kills, keep=4)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u1* u2", "draw A1")
    await played.host(_without("u1"))
    await played.run("r2", "r1", "u2", "draw A2 KILLED")

    await played.run("r3", "r2", "u9", "Done")

    assert played.told() == "u2 r2-c1 =r2-c1 A2 u9 Done"
