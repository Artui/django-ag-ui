from __future__ import annotations

import pytest
from django_spec_agents.contrib.store.models import StoredRunEvent

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 2])
@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_branch_resumes_when_the_logs_of_the_runs_before_it_are_gone(
    kills: bool, keep: int | None
) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u3", "A2 KILLED")
    await played.run("r3", "r1", "u3", "A3")
    await StoredRunEvent.objects.filter(log__run_id__in=["r0", "r1"]).adelete()

    await played.run("r4", "r2", "u5", "Done")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u5 Done"
