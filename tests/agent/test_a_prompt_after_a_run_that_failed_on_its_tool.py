from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_prompt_edited_in_a_run_killed_before_its_save import (
    _COMPACTIONS,
    _two_turns,
)
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _asked, _Thread
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)

_FIRST, _SECOND = _user("n1", "n1"), _user("n2", "n2")
_EDITED = _user("n1", "n1 edited")

_Turns = Callable[[_Thread, bool], Awaitable[None]]


async def _edited_once_answered(thread: _Thread, killed: bool) -> None:
    await thread.turn("n1", source="n0", notes=[])
    await thread.turn("last", source="n1", posted=[_EDITED], notes=[], killed=killed)


async def _edited_once_failed(thread: _Thread, killed: bool) -> None:
    await thread.turn("n1", source="n0", notes=[], fails=True)
    await thread.turn("last", source="n1", posted=[_EDITED], notes=[], killed=killed)


async def _in_one_post(thread: _Thread, killed: bool) -> None:
    await thread.turn("last", source="n0", posted=[_FIRST, _SECOND], notes=[], killed=killed)


async def _each_in_its_run(thread: _Thread, killed: bool) -> None:
    await thread.turn("n1", source="n0", notes=[], fails=True, killed=killed)
    await thread.turn("last", source="n1", posted=[_SECOND], notes=[], killed=killed)


async def _with_the_thread(thread: _Thread, killed: bool) -> None:
    row = thread.row
    await thread.turn("n1", source="n0", posted=[*row, _FIRST], notes=[], killed=killed)
    posted = [*row, _FIRST, _SECOND]
    await thread.turn("last", source="n0", posted=posted, notes=[], killed=killed)


async def _with_the_thread_after_a_failure(thread: _Thread, killed: bool) -> None:
    await thread.turn("n1", source="n0", posted=[*thread.row, _FIRST], notes=[], fails=True)
    posted = [*thread.row, _SECOND]
    await thread.turn("last", source="n1", posted=posted, notes=[], killed=killed)


async def _alone(thread: _Thread, killed: bool) -> None:
    await thread.turn("last", source="n0", posted=[_FIRST], notes=[], killed=killed)


@_COMPACTIONS
@pytest.mark.parametrize(
    ("turns", "prompts"),
    [
        (_edited_once_answered, [("n1", "n1 edited")]),
        (_edited_once_failed, [("n1", "n1 edited")]),
        (_in_one_post, [("n1", "n1"), ("n2", "n2")]),
        (_each_in_its_run, [("n1", "n1"), ("n2", "n2")]),
        (_with_the_thread, [("n1", "n1"), ("n2", "n2")]),
        (_with_the_thread_after_a_failure, [("n1", "n1"), ("n2", "n2")]),
        (_alone, [("n1", "n1")]),
    ],
)
async def test_each_prompt_and_the_result_are_stored_once_where_its_run_was_killed(
    turns: _Turns, prompts: Any, strategy: Any, keep: int | None
) -> None:
    threads = []
    for killed in (False, True):
        thread = await _two_turns(f"typist-{killed}", strategy, keep)
        await thread.turn("n0", source="m2", notes=[()], fails=True)
        await turns(thread, killed)
        await thread.turn("z", source="last", notes=[])
        threads.append(thread)
    saved, stored = threads

    assert _asked(stored) == [("m1", "m1"), ("m2", "m2"), ("n0", "n0"), *prompts, ("z", "z")]
    steps = ["call", "result", *(text for _, text in prompts)]
    said = _said(stored.row)
    assert said[: 5 + len(steps)] == ["m1", "Answer 1.", "m2", "Answer 2.", "n0", *steps]
    assert said.count("result") == 1
    assert _shape(stored.row) == _shape(saved.row)
