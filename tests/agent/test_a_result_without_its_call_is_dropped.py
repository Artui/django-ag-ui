from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai_harness.step_persistence import is_provider_valid

from django_ag_ui.agent.drop_lone_results import drop_lone_results

_ASKED = UserPromptPart("u2")
_CALL = ModelResponse(parts=[ToolCallPart("ask", {}, tool_call_id="c1")])
_RESULT = ToolReturnPart("ask", "blue", tool_call_id="c1")
_RETRY = RetryPromptPart("again", tool_name="ask", tool_call_id="c1")
_NO_CALL = RetryPromptPart("say it as JSON")


@pytest.mark.parametrize("result", [_RESULT, _RETRY], ids=["a-result", "a-retry"])
def test_a_result_whose_call_a_compaction_dropped_goes_and_the_history_can_go_on(
    result: Any,
) -> None:
    history = [ModelRequest(parts=[result, _ASKED]), _CALL, ModelRequest(parts=[result])]
    assert not is_provider_valid(history)

    drop_lone_results(history)

    assert [message.parts for message in history] == [[_ASKED], _CALL.parts, [result]]
    assert is_provider_valid(history)


@pytest.mark.parametrize(
    "history",
    [
        [_CALL, ModelRequest(parts=[_RESULT, _ASKED])],
        [ModelRequest(parts=[_NO_CALL, _ASKED])],
        [ModelRequest(parts=[_RESULT])],
    ],
    ids=["its-call-is-there", "a-retry-of-no-call", "nothing-else-in-the-request"],
)
def test_every_other_part_stays(history: list[Any]) -> None:
    before = [[*message.parts] for message in history]

    drop_lone_results(history)

    assert [message.parts for message in history] == before
