from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _without_u2_the_notes_and_the_record(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in held if m["role"] != "activity" and m["id"] != "u2"]


async def test_a_note_the_host_took_out_of_an_earlier_turn_does_not_come_back() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "send A0")
    await played.run("r1", "r0", "u2", "send A1")
    # With u2 out of the row too, only the copy in r1's log says what r1 began on.
    await played.host(_without_u2_the_notes_and_the_record)

    await played.run("r2", "r1", "u3", "Done")

    assert played.told().split()[:4] == ["u1", "r0-c1", "=r0-c1", "A0"]
