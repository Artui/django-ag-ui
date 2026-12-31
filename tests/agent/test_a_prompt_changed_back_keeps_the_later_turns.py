from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_the_calls_and_answers_after_it_are_still_stored_on_the_next_turn(
    kills: bool,
) -> None:
    played = _Played(kills=kills)
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u2 u5", "send A1")
    await played.run("r2", "r1", "u5*", "send ask KILLED")
    # The answer to the question is posted beside the prompt as it first read.
    await played.run("r3", "r2", "u5 r2-c2?", "note A2 KILLED")

    await played.run("r4", "r3", "u3", "Done")

    calls = "r2-c1 =r2-c1 +r2-c1 r2-c2 =r2-c2 r3-c1 =r3-c1"
    assert played.told() == f"u1 u2 A0 u5 {calls} A2 u3 Done"
