from __future__ import annotations

import pytest
from ag_ui.core import (
    AssistantMessage,
    FunctionCall,
    Message,
    ToolCall,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.proven_run import proven_run
from django_ag_ui.constants import SENT_BY_TOOL_FIELD

_SAYS = AssistantMessage(id="made-up", content="Done.")
_ROW: list[Message] = [
    UserMessage(id="m1", content="m1"),
    AssistantMessage(id="a1", content="Hello."),
    UserMessage(id="m2", content="m2"),
    AssistantMessage(id="a2", content="Done."),
    UserMessage(id="m3", content="m3"),
    AssistantMessage(id="a3", content="It is blue."),
]
_KEPT = AssistantMessage(id="a2", content="Done.")


def test_a_run_is_in_the_turn_of_the_prompt_it_was_posted() -> None:
    placed = proven_run([_SAYS], _ROW, earlier=[], prompts={}, posted={"m2"})

    assert placed == ([_KEPT], None)


def test_an_earlier_prompt_the_run_was_posted_does_not_tell_a_later_turn() -> None:
    assert proven_run([_SAYS], _ROW, earlier=[], prompts={}, posted={"m1"}) == ([], [])


def test_what_follows_the_words_the_thread_holds_is_added() -> None:
    later = AssistantMessage(id="also-made-up", tool_calls=[])

    assert proven_run([_SAYS, later], _ROW, earlier=[], prompts={}, posted=()) == ([], [later])


def test_a_message_a_host_tool_sent_as_the_user_starts_no_turn() -> None:
    sent = UserMessage(id="sent", content="sent", metadata={SENT_BY_TOOL_FIELD: True})
    row = [*_ROW[:3], sent, *_ROW[3:]]

    placed = proven_run([_SAYS], row, earlier=[], prompts={}, posted={"m2"})

    assert placed == ([_KEPT], None)


_CALL = AssistantMessage(
    id="made-up", tool_calls=[ToolCall(id="c1", function=FunctionCall(name="look", arguments="{}"))]
)
_RESULT = ToolMessage(id="made-up", tool_call_id="c1", content="found")


@pytest.mark.parametrize("left", [_CALL, _RESULT, UserMessage(id="m2", content="m2")])
def test_an_id_the_thread_holds_tells_the_turn_without_a_log(left: Message) -> None:
    row = [*_ROW[:3], _CALL, _RESULT, *_ROW[3:]]

    placed = proven_run([left, _SAYS], row, earlier=[], prompts={}, posted=())

    assert placed[0][-1:] == [_KEPT]
    assert placed[1] is None
