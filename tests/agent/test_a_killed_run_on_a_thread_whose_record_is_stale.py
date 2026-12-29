from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from tests.agent.test_a_killed_run_is_read_from_its_log import (
    _changed,
    _of_a_host,
    _with_an_extra,
)

pytestmark = pytest.mark.django_db(transaction=True)


def _named_twice(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``held`` with a second record of the run that saved it, which names another run."""
    record = next(m for m in held if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE)
    return [*held, {**record, "id": "other", "content": {**record["content"], "run": "other"}}]


def _less_the_record(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in held if m.get("activityType") != SAVED_RUN_ACTIVITY_TYPE]


_WHOLE = "u1 r0-c1 =r0-c1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"


@pytest.mark.parametrize(
    ("change", "stored"),
    [
        (_of_a_host(lambda held: held[:-1]), "u1 r0-c1 =r0-c1 u2 r1-c1 =r1-c1 A1 u3 Done"),
        (_of_a_host(_with_an_extra(99)), "u1 r0-c1 =r0-c1 A0 extra u2 r1-c1 =r1-c1 A1 u3 Done"),
        (_named_twice, _WHOLE),
        (_less_the_record, _WHOLE),
    ],
    ids=["last-removed", "put-last", "named-twice", "no-record"],
)
@pytest.mark.parametrize("after_the_kill", [True, False], ids=["since", "before"])
async def test_a_compacted_thread_goes_on_from_its_row_as_the_host_left_it(
    change: Any, stored: str, after_the_kill: bool
) -> None:
    killed, saved = await _changed("draw A0", change, 1, after_the_kill=after_the_kill)

    assert killed.told() == stored
    assert saved.told() == _WHOLE
