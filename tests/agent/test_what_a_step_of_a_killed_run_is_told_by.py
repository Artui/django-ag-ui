from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    FunctionCall,
    ImagePart,
    InputContentUrlSource,
    Message,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
)

from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.reads_alike import reads_alike
from django_ag_ui.agent.with_logged_steps import with_logged_steps
from django_ag_ui.agent.with_settled_notes import with_settled_notes
from django_ag_ui.agent.without_calls import without_calls


def _calls(*names: str) -> AssistantMessage:
    calls = [
        ToolCall(id=name, function=FunctionCall(name="draw", arguments="{}")) for name in names
    ]
    return AssistantMessage(id=f"calls-{'-'.join(names)}", tool_calls=calls)


def _result(name: str) -> ToolMessage:
    return ToolMessage(id=f"result-{name}", tool_call_id=name, content="drawn")


def _told(history: list[ModelMessage]) -> list[str]:
    return [
        " ".join(f"{part.part_kind} {getattr(part, 'tool_call_id', '')}" for part in message.parts)
        for message in history
    ]


def _called(name: str) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart("draw", {}, tool_call_id=name)])


def test_a_lost_step_goes_after_the_retry_that_a_failed_call_was_answered_with() -> None:
    retry = ModelRequest(parts=[RetryPromptPart("no", tool_name="draw", tool_call_id="a")])
    thread: list[Message] = [_calls("a"), _result("a"), _calls("b"), _result("b")]

    read = with_logged_steps([_called("a"), retry], thread, run_id="r1")

    assert _told(read) == ["tool-call a", "retry-prompt a", "tool-call b", "tool-return b"]


def test_a_step_with_a_call_that_no_result_answers_is_not_loaded() -> None:
    thread: list[Message] = [UserMessage(id="u1", content="u1"), _calls("a"), _result("a")]
    history = with_logged_steps([], [], last=[thread[0]], run_id="r1")
    prompted = with_logged_steps(history, [*thread, _calls("b", "c"), _result("b")], run_id="r1")

    assert "tool-call b tool-call c" not in _told(prompted)


def test_a_result_is_not_loaded_after_a_call_that_the_history_holds_open() -> None:
    thread: list[Message] = [_calls("a"), _result("a")]

    assert _told(with_logged_steps([_called("a")], thread, run_id="r1")) == ["tool-call a"]


def test_a_result_without_text_stays_where_a_call_is_dropped() -> None:
    empty = ToolMessage(id="t", tool_call_id="a", content="")

    assert without_calls([_calls("a"), empty, _calls("b")], {"b"}) == [_calls("a"), empty]


def test_only_a_note_is_put_back_from_the_thread() -> None:
    answer = AssistantMessage(id="a", content="A")
    chart = ActivityMessage(id="x", activity_type="chart", content={"of": "a"})

    assert with_settled_notes([answer], [answer, chart]) == [answer]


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
