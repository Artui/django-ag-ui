from __future__ import annotations

import pytest

from tests.agent.replay.older_release import older_release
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
