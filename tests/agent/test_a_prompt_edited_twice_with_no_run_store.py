from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1, 2])
async def test_the_last_edit_has_no_step_of_the_edit_before_it(keep: int | None) -> None:
    played = _Played(keep=keep, logs=False)
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u2*", "note FAIL KILLED")
    await played.run("r2", "r1", "u2! u5", "A2 KILLED")
    await played.run("r3", "r2", "u6", "FAIL KILLED")

    await played.run("r4", "r2", "u7", "Done")

    assert played.told() == "u1 u2! u5 A2 u7 Done"
