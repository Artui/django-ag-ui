from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai_harness.compaction import _summarizing_compaction as harness

from django_ag_ui.agent.without_kept_copies import without_kept_copies

_AUTHORS = TextContent("a note", metadata={"source": "wake"})


@pytest.mark.parametrize("content", ["a note", ["a note"], [_AUTHORS]])
def test_a_copy_the_harness_kept_is_left_out_and_what_it_copied_is_not(content: Any) -> None:
    prompt = UserPromptPart(content)
    copy = harness._mark_kept(prompt)
    result = ToolReturnPart("look", "ok", "c1")
    answer = ModelResponse(parts=[TextPart("done")])
    own: list[ModelMessage] = [ModelRequest(parts=[result, prompt]), answer]

    assert without_kept_copies(own) == own
    assert without_kept_copies([ModelRequest(parts=[copy]), answer]) == [answer]
    [left] = without_kept_copies([ModelRequest(parts=[result, copy])])
    assert left.parts == [result]
