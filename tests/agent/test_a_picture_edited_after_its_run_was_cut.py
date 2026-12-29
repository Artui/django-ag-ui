from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1, 2])
async def test_an_edit_of_a_picture_another_branch_replaced_drops_its_old_steps(
    keep: int | None,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u1#", "note note FAIL KILLED")
    await played.run("r2", "r1", "u3", "note A2 KILLED")
    await played.run("r3", "r2", "u1*", "A3 KILLED")

    await played.run("r4", "r2", "u1*", "Done")

    assert played.told() == "u1* Done"
