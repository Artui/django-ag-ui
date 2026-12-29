from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


async def _told(keep: int, *runs: tuple[str, str, str, str]) -> str:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    for run in runs:
        await played.run(*run)
    return played.told()


@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize(
    ("together", "again", "left"),
    [
        pytest.param("u2 u3", "u3", "u2 u3", id="the-last"),
        pytest.param("u2 u3", "u2", "u2", id="the-first"),
        pytest.param("u2 u3 u4", "u3 u4", "u2 u3 u4", id="two-of-three"),
        pytest.param("u2 u3", "u4 u3", "u2 u4 u3", id="after-a-new-one"),
        pytest.param("u2 u3#", "u3#", "u2 u3#", id="a-picture"),
    ],
)
async def test_a_part_of_a_killed_turn_asked_again_drops_the_answer_to_the_whole(
    together: str, again: str, left: str, keep: int
) -> None:
    first = ("r1", "r0", together, "note A1 KILLED")

    assert await _told(keep, first, ("r2", "r1", again, "Done")) == f"u1 A0 {left} Done"


@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize("sent", ["u2 u3", "u3", "u3#"], ids=["two", "one", "a-picture"])
async def test_a_whole_killed_turn_asked_again_goes_after_what_is_still_read(
    sent: str, keep: int
) -> None:
    first = ("r1", "r0", sent, "note A1 KILLED")

    told = await _told(keep, first, ("r2", "r1", sent, "Done"))

    assert told == f"u1 A0 r1-c1 =r1-c1 A1 {sent} Done"


async def test_the_turns_after_the_answer_of_two_prompts_go_with_it() -> None:
    first = ("r1", "r0", "u2 u3", "note A1 KILLED")
    second = ("r2", "r1", "u4", "note A2 KILLED")

    told = await _told(4, first, second, ("r3", "r2", "u3", "Done"))

    assert told == "u1 A0 u2 u3 Done"


@pytest.mark.parametrize("keep", [1, 2])
async def test_an_answer_to_a_prompt_sent_alone_after_an_unanswered_one_stays(keep: int) -> None:
    unanswered = ("r1", "r0", "u2", "FAIL")
    alone = ("r2", "r1", "u3", "note A2 KILLED")

    told = await _told(keep, unanswered, alone, ("r3", "r2", "u3", "Done"))

    assert told == "u1 A0 u2 r2-c1 =r2-c1 A2 u3 Done"


@pytest.mark.parametrize("keep", [1, 2])
async def test_a_prompt_of_two_that_was_then_asked_alone_keeps_that_answer(keep: int) -> None:
    first = ("r1", "r0", "u2 u3", "note A1 KILLED")
    alone = ("r2", "r1", "u3", "note A2 KILLED")

    told = await _told(keep, first, alone, ("r3", "r2", "u3", "Done"))

    assert told == "u1 A0 u2 r2-c1 =r2-c1 A2 u3 Done"


@pytest.mark.parametrize(
    ("sent", "again"),
    [("u3!", "u3@"), ("u3#", "u3~"), ("u3#", "u3")],
    ids=["beside-a-text", "alone", "for-a-text"],
)
async def test_a_prompt_whose_picture_was_replaced_drops_its_old_answer(
    sent: str, again: str
) -> None:
    first = ("r1", "r0", sent, "note A1 KILLED")

    assert await _told(1, first, ("r2", "r1", again, "Done")) == f"u1 A0 {again} Done"


async def test_a_picture_replaced_ahead_of_a_new_prompt_drops_the_old_answer() -> None:
    first = ("r1", "r0", "u2 u3#", "note A1 KILLED")

    assert await _told(1, first, ("r2", "r1", "u3~ u4", "Done")) == "u1 A0 u2 u3~ u4 Done"


async def test_a_call_whose_answer_was_posted_ahead_of_its_prompt_is_not_left_open() -> None:
    asked = ("r1", "r0", "u2", "draw note ask KILLED")

    told = await _told(2, asked, ("r2", "r1", "r1-c3? u2", "Done"))

    assert told == "u1 A0 r1-c1 =r1-c1 r1-c2 =r1-c2 u2 Done"
