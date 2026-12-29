from __future__ import annotations

import pytest

from tests.agent.replay.older_release import older_release
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played
from tests.agent.test_a_resumed_thread_keeps_what_it_held import _story

pytestmark = pytest.mark.django_db(transaction=True)

_STORED = [("r0", None, "u1", "A1"), ("r1", "r0", "u2", "A2"), ("r2", "r1", "u3", "A3")]


@pytest.mark.parametrize("keep", [None, 1, 2])
@pytest.mark.parametrize("logged", [True, False])
@pytest.mark.parametrize(
    ("source", "told"), [("r0", "u1 A1 u4 A4"), ("r1", "u1 A1 u2 A2 u4 A4")], ids=["r0", "r1"]
)
async def test_the_turns_after_an_earlier_run_go_when_that_one_is_resumed(
    source: str, told: str, logged: bool, keep: int | None
) -> None:
    with older_release():
        story = await _story(_STORED, logged=logged, keep=keep)

    await story.turn("r3", source, "u4", "A4")

    assert story.told() == told


@pytest.mark.parametrize("keep", [None, 1, 2])
@pytest.mark.parametrize("logged", [True, False])
async def test_they_go_where_every_answer_reads_the_same(logged: bool, keep: int | None) -> None:
    scripts = ("send ok", "send ok", "ok")
    alike = [(*turn[:3], script) for turn, script in zip(_STORED, scripts, strict=True)]
    with older_release():
        story = await _story(alike, logged=logged, keep=keep)

    await story.turn("r3", "r1", "u4", "ok")

    assert story.told() == "u1 send +more +again ok u2 send +more +again ok u4 ok"


@pytest.mark.parametrize(
    ("stored", "last", "keep", "told"),
    [
        (
            [
                _STORED[0],
                ("r1", "r0", "u2", "draw ask"),
                ("r2", "r1", "u3 r1-c2?", "A2"),
                ("r3", "r0", "u3", "A3"),
            ],
            "r2",
            4,
            "u1 A1 r1-c1 =r1-c1 r1-c2 u3 =r1-c2 A2 u5 A5",
        ),
        (
            [
                _STORED[0],
                ("r1", "r0", "u2", "draw send B1"),
                ("r2", "r1", "u3", "B2"),
                ("r3", "r2", "u4", "B3"),
                ("r4", "r0", "u3", "B4"),
            ],
            "r3",
            4,
            "u1 A1 B1 u3 B2 u4 B3 u5 A5",
        ),
        (
            [("r0", None, "u1", "draw A1"), ("r1", "r0", "u2", "B1"), ("r2", None, "u2", "B2")],
            "r1",
            2,
            "u1 A1 u2 B1 u5 A5",
        ),
    ],
    ids=["calls", "an-answer", "the-first-prompt"],
)
async def test_a_run_keeps_what_came_before_a_prompt_another_branch_was_sent_too(
    stored: list[tuple[str, str | None, str, str]], last: str, keep: int, told: str
) -> None:
    played = _Played(keep=keep, logs=False)
    with older_release():
        for run in stored:
            await played.run(*run)

    await played.run("r5", last, "u5", "A5")

    assert played.told() == told


async def test_a_call_keeps_the_id_the_client_knows_where_its_run_is_resumed() -> None:
    played = _Played(keep=None, logs=False)
    with older_release():
        for run in [_STORED[0], ("r1", "r0", "u2", "send ask"), ("r2", "r1", "u3", "A3")]:
            await played.run(*run)

    await played.run("r3", "r1", "r1-c2?", "A4")

    # Only the call the client answers is new to the stored thread.
    assert (await played._player._stored())["strange"] == [6]
