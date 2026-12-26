from __future__ import annotations

from datetime import timedelta

from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart

from django_ag_ui.agent.agent_session import _notes_after
from django_ag_ui.agent.types.delivery import Delivery


def test_a_prompt_joined_to_the_same_result_is_no_note() -> None:
    returned, note = ToolReturnPart("look", "ok", tool_call_id="c1"), UserPromptPart("a note")
    marks = {Delivery.KEY: {"n1": [Delivery.told(note)]}}
    prompt = UserPromptPart("an older prompt", timestamp=note.timestamp + timedelta(seconds=1))
    request = ModelRequest(parts=[returned, note, prompt], metadata=marks)

    assert _notes_after({"c1"}, request) == [note]
    assert _notes_after({"c2"}, request) == []
