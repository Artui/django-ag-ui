from __future__ import annotations

import pytest
from ag_ui.core import (
    AssistantMessage,
    FunctionCall,
    Message,
    ReasoningMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,  # ty: ignore[deprecated]
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.ui._utils import set_ui_message_id

from django_ag_ui.agent.unsaved_since import unsaved_since

_NOTE = ModelRequest(parts=[CompactionPart(content="SUMMARY")])


def _prompt(run_id: str, message_id: str | None = None) -> ModelRequest:
    request = ModelRequest(parts=[UserPromptPart("hi")], run_id=run_id)
    if message_id is not None:
        set_ui_message_id(request, message_id)
    return request


def _said(run_id: str, text: str = "done") -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)], run_id=run_id)


def _user(message_id: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content="hi")


def _answer(content: str | None = "done", *calls: str) -> AssistantMessage:
    made = [
        ToolCall(id=call, type="function", function=FunctionCall(name="look", arguments="{}"))
        for call in calls
    ]
    return AssistantMessage(id="a", role="assistant", content=content, tool_calls=made or None)


def _result(call: str) -> ToolMessage:
    return ToolMessage(id="t", role="tool", content="ok", tool_call_id=call)


_ROW: list[Message] = [
    _user("u1"),
    ReasoningMessage(id="r", role="reasoning", content=""),
    _answer(""),
    _answer(),
]


def test_a_compacted_run_the_row_holds_nothing_of_is_unsaved() -> None:
    history: list[ModelMessage] = [_NOTE, _prompt("r1", "u1"), _prompt("r2", "u2"), _said("r2")]

    assert unsaved_since(history, _ROW) == 2
    assert unsaved_since(history, [*_ROW, _user("u2")]) is None


def test_without_a_strategys_compaction_no_run_is_unsaved() -> None:
    own: list[ModelMessage] = [_prompt("r2", "u2"), _said("r2")]
    streamed = ModelResponse(parts=[CompactionPart(content="the provider's")], run_id="r1")

    assert unsaved_since(own, _ROW) is None
    assert unsaved_since([streamed, *own], _ROW) is None
    assert unsaved_since([_NOTE, *own], _ROW) == 1


def test_every_run_the_row_holds_nothing_of_is_unsaved_up_to_the_newest_it_holds() -> None:
    history: list[ModelMessage] = [
        _NOTE,
        _prompt("r1", "u1"),
        _said("r1"),
        _prompt("r2", "u2"),
        _said("r2"),
        _prompt("r3", "u3"),
        _said("r3"),
    ]

    assert unsaved_since(history, _ROW) == 3
    assert unsaved_since(history, [*_ROW, _user("u2")]) == 5
    assert unsaved_since(history, [*_ROW, _user("u3")]) is None


@pytest.mark.parametrize(
    ("message", "held"),
    [
        (ModelResponse(parts=[ToolCallPart("look", {}, "c1")], run_id="r2"), _answer(None, "c1")),
        (ModelRequest(parts=[ToolReturnPart("look", "ok", "c1")], run_id="r2"), _result("c1")),
        (
            ModelRequest(
                parts=[RetryPromptPart("no", tool_name="look", tool_call_id="c1")],  # ty: ignore[deprecated]
                run_id="r2",
            ),
            _result("c1"),
        ),
    ],
    ids=["call", "result", "retry"],
)
def test_a_run_is_saved_where_the_row_holds_its_call_or_its_result(
    message: ModelMessage, held: Message
) -> None:
    history = [_NOTE, message, _said("r2", "elsewhere")]

    assert unsaved_since(history, _ROW) == 1
    assert unsaved_since(history, [*_ROW, held]) is None


def test_a_run_that_answered_a_stored_call_is_unsaved_until_its_result_is_stored() -> None:
    answered = ModelRequest(parts=[ToolReturnPart("look", "ok", "c1")], run_id="r2")

    assert unsaved_since([_NOTE, answered], [_user("u1"), _answer(None, "c1")]) == 1


def test_an_answer_that_reads_as_a_stored_one_does_not_make_a_named_run_saved() -> None:
    assert unsaved_since([_NOTE, _prompt("r2", "u2"), _said("r2")], _ROW) == 1


def test_a_run_left_with_its_text_alone_is_told_by_that() -> None:
    retried = ModelRequest(parts=[RetryPromptPart("no")], run_id="r2")  # ty: ignore[deprecated]

    assert unsaved_since([_NOTE, retried, _said("r2")], _ROW) is None
    assert unsaved_since([_NOTE, _prompt("r2"), _said("r2", "elsewhere")], _ROW) == 1


def test_a_private_tools_call_does_not_name_a_run_whose_row_never_holds_it() -> None:
    called = ModelResponse(
        parts=[ToolCallPart("look", {}, "c1", ui_visibility="private")], run_id="r2"
    )
    returned = ModelRequest(
        parts=[ToolReturnPart("look", "ok", "c1", ui_visibility="private")], run_id="r2"
    )

    assert unsaved_since([_NOTE, called, returned, _said("r2")], _ROW) is None
    assert unsaved_since([_NOTE, called, returned, _said("r2", "elsewhere")], _ROW) == 1


def test_adjacent_texts_are_told_by_the_answer_they_are_stored_as() -> None:
    said = ModelResponse(parts=[TextPart("do"), TextPart("ne")], run_id="r2")

    assert unsaved_since([_NOTE, said], _ROW) is None


def test_a_prompt_with_no_id_leaves_the_run_to_its_text() -> None:
    assert unsaved_since([_NOTE, _prompt("r2"), _said("r2")], _ROW) is None


@pytest.mark.parametrize("part", [TextPart(""), ThinkingPart(""), ThinkingPart("hm")])
def test_a_run_nothing_can_tell_keeps_the_turns(part: TextPart | ThinkingPart) -> None:
    assert unsaved_since([_NOTE, ModelResponse(parts=[part], run_id="r2")], _ROW) == 1


def test_a_history_with_no_run_left_keeps_the_turns() -> None:
    assert unsaved_since([_NOTE], _ROW) == 1


def test_a_run_left_with_its_reasoning_alone_is_told_by_that() -> None:
    thought = ModelResponse(parts=[ThinkingPart("hm")], run_id="r2")
    held = ReasoningMessage(id="r2", role="reasoning", content="hm")

    assert unsaved_since([_NOTE, thought], [*_ROW, held]) is None


def test_reasoning_that_reads_as_a_stored_one_does_not_make_a_run_with_text_saved() -> None:
    said = ModelResponse(parts=[ThinkingPart("hm"), TextPart("elsewhere")], run_id="r2")
    held = ReasoningMessage(id="r2", role="reasoning", content="hm")

    assert unsaved_since([_NOTE, said], [*_ROW, held]) == 1


def test_an_enqueued_message_with_no_prompt_does_not_name_a_run() -> None:
    enqueued = ModelRequest(parts=[SystemPromptPart("be brief")], run_id="r2")
    set_ui_message_id(enqueued, "s1")

    assert unsaved_since([_NOTE, enqueued, _said("r2")], _ROW) is None
