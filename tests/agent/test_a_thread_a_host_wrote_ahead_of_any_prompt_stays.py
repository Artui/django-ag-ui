from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _said(name: str) -> dict[str, Any]:
    role = "user" if name.startswith("u") else "assistant"
    return {"id": name, "role": role, "content": name}


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
@pytest.mark.parametrize(
    ("row", "posted", "added"),
    [
        pytest.param([_said("welcome")], "u1", ["u1"], id="greeting"),
        pytest.param([_said("report-1"), _said("report-2")], "u1", ["u1"], id="reports"),
        pytest.param([*map(_said, ("welcome", "u1", "one", "u2", "two"))], "u1", [], id="greeted"),
        pytest.param([*map(_said, ("one", "u2", "two", "u3", "three"))], "u2", [], id="deleted"),
    ],
)
async def test_it_stays_where_a_run_that_resumes_nothing_is_killed(
    row: list[dict[str, Any]], posted: str, added: list[str], logs: bool
) -> None:
    played = _Played(logs=logs)
    await played.run("r0", None, "u0", "A0")
    await played.host(lambda _: row)

    await played.run("r1", None, posted, "send A1 KILLED")

    kept: list[dict[str, Any]] = []
    await played.host(lambda messages: kept.extend(messages) or messages)
    kept = [message for message in kept if message["role"] != "activity"]
    assert [m["id"] for m in kept] == [*(m["id"] for m in row), *added]
