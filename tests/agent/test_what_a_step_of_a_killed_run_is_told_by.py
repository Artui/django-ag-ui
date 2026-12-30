from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import (
    AssistantMessage,
    FunctionCall,
    ImagePart,
    InputContentUrlSource,
    ToolCall,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.reads_alike import reads_alike
from django_ag_ui.agent.without_calls import without_calls


def _calls(*names: str) -> AssistantMessage:
    calls = [
        ToolCall(id=name, function=FunctionCall(name="draw", arguments="{}")) for name in names
    ]
    return AssistantMessage(id=f"calls-{'-'.join(names)}", tool_calls=calls)


def test_a_result_without_text_stays_where_a_call_is_dropped() -> None:
    empty = ToolMessage(id="t", tool_call_id="a", content="")

    assert without_calls([_calls("a"), empty, _calls("b")], {"b"}) == [_calls("a"), empty]


def test_an_event_of_a_kind_this_release_does_not_know_is_passed_over() -> None:
    events: list[dict[str, Any]] = [
        {"type": "OF_A_LATER_RELEASE"},
        {"type": "TEXT_MESSAGE_START", "messageId": "a", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "a", "delta": "A"},
        {"type": "TEXT_MESSAGE_END", "messageId": "a"},
    ]

    assert [message.content for message in logged_steps(events).streamed()] == ["A"]


@pytest.mark.parametrize("answer_first", [True, False])
def test_messages_of_two_roles_are_not_compared_as_prompts(answer_first: bool) -> None:
    picture = ImagePart(source=InputContentUrlSource(value="https://e.x/a.png"))
    prompt = UserMessage(id="u1", content=[picture])
    answer = AssistantMessage(id="u1", content="A")

    assert reads_alike(answer, prompt) if answer_first else reads_alike(prompt, answer)
