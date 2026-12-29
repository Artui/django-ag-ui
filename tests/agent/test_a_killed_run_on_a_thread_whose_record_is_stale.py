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


@pytest.mark.parametrize("change", [_named_twice, _less_the_record], ids=["twice", "no-record"])
@pytest.mark.parametrize("after_the_kill", [True, False], ids=["since", "before"])
async def test_a_compacted_thread_whose_record_is_stale_goes_on_whole(
    change: Any, after_the_kill: bool
) -> None:
    killed, saved = await _changed("draw A0", change, 1, after_the_kill=after_the_kill)

    assert killed.told() == _WHOLE
    assert saved.told() == _WHOLE


_LAST_REMOVED = _of_a_host(lambda held: held[:-1])
_PUT_LAST = _of_a_host(_with_an_extra(99))


@pytest.mark.parametrize(
    ("change", "stored"),
    [
        (_LAST_REMOVED, "u1 r0-c1 =r0-c1 u2 r1-c1 =r1-c1 A1 u3 Done"),
        (_PUT_LAST, "u1 r0-c1 =r0-c1 A0 extra u2 r1-c1 =r1-c1 A1 u3 Done"),
    ],
    ids=["last-removed", "put-last"],
)
async def test_a_compacted_thread_goes_on_from_its_row_as_a_host_left_it_before_the_run(
    change: Any, stored: str
) -> None:
    killed, saved = await _changed("draw A0", change, 1, after_the_kill=False)

    assert killed.told() == stored
    assert saved.told() == stored


@pytest.mark.parametrize(
    ("change", "after_a_kill", "after_a_save"),
    [
        (_LAST_REMOVED, "A0 r1-c1 =r1-c1 A1 u3 Done", "A0 u2 r1-c1 =r1-c1 u3 Done"),
        (_PUT_LAST, "A0 u2 extra r1-c1 =r1-c1 A1 u3 Done", "A0 u2 r1-c1 =r1-c1 A1 extra u3 Done"),
    ],
    ids=["last-removed", "put-last"],
)
async def test_a_host_changes_the_last_message_that_the_run_before_had_stored(
    change: Any, after_a_kill: str, after_a_save: str
) -> None:
    """A killed run had stored its prompt alone, so that is the last one, and its steps follow."""
    killed, saved = await _changed("draw A0", change, 1)

    assert killed.told() == f"u1 r0-c1 =r0-c1 {after_a_kill}"
    assert saved.told() == f"u1 r0-c1 =r0-c1 {after_a_save}"
