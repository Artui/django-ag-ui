from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _sliding, _thread
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)


async def test_a_turn_of_another_killed_run_is_not_kept_with_the_resumed_one() -> None:
    thread = await _thread("editor", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("failed", source="m1", notes=[], fails=True)
    await thread.turn("other", source="failed", notes=[], killed=True)
    edit = [_user("failed", "failed edited")]
    await thread.turn("edit", source="other", posted=edit, notes=[], killed=True)

    await thread.turn("last", source="edit", notes=[])

    asked = ["failed edited", "Answer 4.", "last", "Answer 5."]
    assert _said(thread.row) == ["m1", "Answer 1.", *asked]


async def test_a_call_is_stored_where_the_answer_after_it_reads_as_the_old_one() -> None:
    steps: list[Any] = [
        "first",
        "ok",
        {0: DeltaToolCall("_look", "{}", tool_call_id="again")},
        "ok",
        "last",
    ]

    async def stream(_messages: Any, _info: Any) -> Any:
        yield steps.pop(0)

    model = FunctionModel(stream_function=stream)
    thread = await _thread("retrier", _sliding(), capabilities=[], model=model)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    whole = [*thread.row[:2], _user("m2", "m2")]
    await thread.turn("retry", posted=whole, notes=[()], killed=True)

    await thread.turn("m3", source="retry", notes=[])

    assert [m["toolCallId"] for m in thread.row if m["role"] == "tool"] == ["again"]
    assert [m["content"] for m in thread.row if m["role"] == "user"] == ["m1", "m2", "m3"]
