from __future__ import annotations

from ag_ui.core import (
    AssistantMessage,
    BaseEvent,
    FunctionCall,
    Message,
    ReasoningMessage,
    ReasoningMessageContentEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    TextMessageContentEvent,
    TextMessageStartEvent,
    ToolCall,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    ToolMessage,
)

from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.constants import SENT_BY_TOOL_FIELD

_MARK = {SENT_BY_TOOL_FIELD: True}


def _called(n: int, parent: str | None = None) -> list[BaseEvent]:
    return [
        ToolCallStartEvent(tool_call_id=f"c{n}", tool_call_name="f", parent_message_id=parent),
        ToolCallArgsEvent(tool_call_id=f"c{n}", delta="{}"),
        ToolCallEndEvent(tool_call_id=f"c{n}"),
    ]


def _result(n: int) -> ToolCallResultEvent:
    return ToolCallResultEvent(message_id=f"t{n}", tool_call_id=f"c{n}", content="ok")


def _text(message_id: str, text: str, metadata: dict[str, bool] | None = None) -> list[BaseEvent]:
    return [
        TextMessageStartEvent(message_id=message_id, metadata=metadata),
        TextMessageContentEvent(message_id=message_id, delta=text),
    ]


def _thought(message_id: str, metadata: dict[str, bool] | None = None) -> list[BaseEvent]:
    return [
        ReasoningStartEvent(message_id=message_id, metadata=metadata),
        ReasoningMessageStartEvent(message_id=message_id, metadata=metadata),
        ReasoningMessageContentEvent(message_id=message_id, delta=f"thought {message_id}"),
    ]


def _calls(message_id: str, n: int) -> AssistantMessage:
    call = ToolCall(id=f"c{n}", function=FunctionCall(name="f", arguments="{}"))
    return AssistantMessage(id=message_id, tool_calls=[call])


def _tool(n: int) -> ToolMessage:
    return ToolMessage(id=f"dumped-t{n}", tool_call_id=f"c{n}", content="ok")


def _stored(events: list[BaseEvent], dumped: list[Message]) -> list[str]:
    transcript = RunTranscript()
    for event in events:
        transcript.add(event)
    return [message.id for message in transcript.with_streamed_steps(dumped)]


def test_a_message_sent_in_a_step_a_compaction_cut_is_stored_once_after_it() -> None:
    events = [
        *_called(0, "a0"), _result(0), *_text("m1", "sent", _MARK), *_thought("m2", _MARK),
        *_text("blank", ""), *_called(1, "a1"), _result(1), *_text("r", "done"),
    ]  # fmt: skip
    dumped = [_calls("x", 1), _tool(1), AssistantMessage(id="y", content="done")]

    stored = _stored(events, dumped)

    assert stored[:6] == ["a0", "t0", "m1", "m2", "a1", "t1"]
    assert len(stored) == 7


def test_a_message_after_a_call_announced_with_no_parent_follows_that_call() -> None:
    events = [*_called(0), *_text("m1", "sent", _MARK), _result(0)]

    assert _stored(events, [_calls("dumped", 0), _tool(0)]) == ["dumped", "m1", "t0"]


def test_a_message_after_a_text_the_dump_holds_otherwise_follows_the_step_before() -> None:
    events = [*_called(0, "a0"), _result(0), *_text("r", "said"), *_text("m1", "sent", _MARK)]
    dumped = [_calls("x", 0), _tool(0), AssistantMessage(id="other", content="else")]

    assert _stored(events, dumped) == ["a0", "t0", "m1", "other"]


def test_a_message_sent_before_anything_comes_first() -> None:
    events = [*_text("m1", "sent", _MARK), *_thought("r1")]
    dumped = [ReasoningMessage(id="x", content="thought r1")]

    assert _stored(events, dumped) == ["m1", "r1"]
