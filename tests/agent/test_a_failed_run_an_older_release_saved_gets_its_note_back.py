from __future__ import annotations

from dataclasses import replace

import pytest

from tests.agent.test_a_resumed_thread_keeps_what_it_held import _story

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("logged", [True, False], ids=["logged", "steps-only"])
@pytest.mark.parametrize("first", ["u0*", "u0"])
async def test_the_next_run_stores_what_a_tool_enqueued(first: str, logged: bool) -> None:
    turns = [
        ("r0", None, "u0", "A1"),
        ("r1", "r0", f"{first} u1", "A2"),
        ("r2", "r1", "u2", "send note FAIL"),
    ]
    story = await _story(turns, logged=logged)
    row = story.store.rows["t1"]
    # A release before 0.137.0 stored neither what the tool enqueued nor the run that saved it.
    held = [message for message in row.messages if message["role"] != "activity"]
    story.store.rows["t1"] = replace(row, messages=held)

    await story.turn("r3", "r2", "u3", "A4")

    answered = "u0* u1" if first == "u0*" else "u0 A1 u1"
    assert story.told() == f"{answered} A2 u2 send +more +again note u3 A4"
