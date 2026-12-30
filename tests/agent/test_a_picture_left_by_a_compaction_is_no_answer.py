from __future__ import annotations

import pytest

from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


async def test_the_stored_answer_ahead_of_an_edit_stays_with_no_run_store() -> None:
    played = _Played()
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", 4, [paints], logs=False), played.user)
    await played.run("r0", None, "u1 u2", "draw A0")
    await played.run("r1", "r0", "u3", "send paint FAIL")
    await played.run("r2", "r1", "u3* u5", "send draw FAIL")
    await played.run("r3", "r2", "u5*", "draw FAIL")

    await played.run("r4", "r2", "u7", "A4")

    said = [m["role"] for m in played.thread][:7]
    assert said == ["user", "user", "assistant", "tool", "assistant", "user", "user"]
    assert played.thread[4]["content"] == "A0"
