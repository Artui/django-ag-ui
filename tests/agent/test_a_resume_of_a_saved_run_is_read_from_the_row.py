from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from tests.agent.logs_no_copy import logs_no_copy
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _without_the_record_and_the_answers(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept = [m for m in held if m.get("activityType") != SAVED_RUN_ACTIVITY_TYPE]
    return [m for m in kept if m.get("content") not in ("A0", "A1")]


async def test_an_earlier_answer_the_host_deleted_does_not_come_back_from_the_run_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As a thread stored by an older release: no record in the row, no copy in a log.
    logs_no_copy(monkeypatch)
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(_without_the_record_and_the_answers)

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 u2 A1 u3 Done"
