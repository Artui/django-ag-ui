from __future__ import annotations

import pytest

from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1])
@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_resume_keeps_the_empty_prompt(kills: bool, keep: int | None) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "A0")
    posted = [{"id": "u2", "role": "user", "content": "", "metadata": {"m": "u2"}}]
    step = Step("r1", "r0", "", posted, whole=False, script=["draw", "A1"], killed=True)
    await played._player.run(step, kills=kills)

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"
