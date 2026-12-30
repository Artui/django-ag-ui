from __future__ import annotations

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    FunctionCall,
    Message,
    ReasoningMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.in_shown_order import in_shown_order
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.constants import SENT_BY_TOOL_FIELD


def _user(message_id: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=message_id)


def _asks(message_id: str, *calls: str) -> AssistantMessage:
    function = FunctionCall(name="send", arguments="{}")
    made = [ToolCall(id=call, type="function", function=function) for call in calls]
    return AssistantMessage(id=message_id, role="assistant", tool_calls=made)


def _answer(message_id: str, call: str) -> ToolMessage:
    return ToolMessage(id=message_id, role="tool", tool_call_id=call, content=message_id)


def _note(message_id: str, *, by_tool: bool = True) -> AssistantMessage:
    metadata = {SENT_BY_TOOL_FIELD: True} if by_tool else None
    return AssistantMessage(id=message_id, role="assistant", content="n", metadata=metadata)


def _thought(message_id: str) -> ReasoningMessage:
    return ReasoningMessage(id=message_id, role="reasoning", content=message_id)


def _activity(message_id: str) -> ActivityMessage:
    return ActivityMessage(id=message_id, role="activity", activity_type="chart", content={})


def _ids(messages: list[Message]) -> list[str]:
    return [message.id for message in messages]


_ASKED = [_user("u1"), _asks("a1", "c0", "c1")]
_T0, _T1 = _answer("t0", "c0"), _answer("t1", "c1")


@pytest.mark.parametrize(
    ("stored", "posted", "shown"),
    [
        ([_T0, _note("m0"), _T1], [_T0, _T1, _note("m0")], ["t0", "t1", "m0"]),
        ([_T0, _T1], [_T1, _T0], ["t1", "t0"]),
        ([_T0, _T1], [_T1, _thought("g"), _T0], ["t1", "t0"]),
        ([_T0, _T1], [_T1, _activity("x"), _T0], ["t1", "t0"]),
        ([_T0, _T1, _thought("g")], [_T1, _thought("g"), _T0], ["t0", "t1", "g"]),
        ([_T0, _note("m0", by_tool=False), _T1], [_T0, _T1, _note("m0")], ["t0", "m0", "t1"]),
        ([_T0, _T1], [_T1], ["t0", "t1"]),
        ([_T0, _T1], [_T1, _T0, _answer("t2", "c2")], ["t0", "t1"]),
    ],
    ids=[
        "a note between two answers",
        "the answers in another order",
        "a thought the row lacks",
        "a view the client posts",
        "a thought the row holds",
        "a message of the model",
        "an answer the client lacks",
        "an answer the row lacks",
    ],
)
def test_only_the_same_answers_of_a_turn_take_the_order_of_the_client(
    stored: list[Message], posted: list[Message], shown: list[str]
) -> None:
    ordered = in_shown_order([*_ASKED, *stored], [*_ASKED, *posted])

    assert _ids(ordered) == ["u1", "a1", *shown]


def test_a_thread_that_opens_with_an_answer_keeps_its_order() -> None:
    assert _ids(in_shown_order([_T0, _user("u1")], [_user("u1")])) == ["t0", "u1"]


_SECOND = _answer("t9", "c1")


@pytest.mark.parametrize(
    ("asks", "posted", "left_out"),
    [
        ("c1", [_T0, _T1, _SECOND, _user("u2"), _asks("a2")], True),
        ("c1", [_T0, _T1, _user("u2"), _asks("a2"), _SECOND], False),
        ("c1", [_T0, _T1, _user("u2"), _asks("a2")], False),
        ("c9", [_T0, _T1, _SECOND, _user("u2"), _asks("a2")], False),
    ],
    ids=["under the first call", "where the row has it", "not shown", "its own call id"],
)
def test_only_an_answer_a_repeated_call_id_moved_is_left_out(
    asks: str, posted: list[Message], left_out: bool
) -> None:
    second = _answer("t9", asks)
    stored = [*_ASKED, _T0, _T1, _user("u2"), _asks("a2", asks), second]

    ordered = _ids(in_shown_order(stored, [*_ASKED, *posted]))

    assert ordered == ["u1", "a1", "t0", "t1", "u2", "a2", *([] if left_out else ["t9"])]


def test_a_note_that_followed_a_moved_answer_still_agrees() -> None:
    stored = [_user("u1"), _asks("a1", "c1"), _T1, _user("u2"), _asks("a2", "c1"), _SECOND]
    stored += [_note("m9"), _activity("x9")]
    posted = [_user("u1"), _asks("a1", "c1"), _T1, _SECOND, _user("u2"), _asks("a2"), _note("m9")]

    assert _ids(with_stored_activities(posted, stored)) == [
        *("u1", "a1", "t1", "t9", "u2", "a2", "m9", "x9")
    ]


def test_an_answer_the_client_lacks_still_ends_the_agreement() -> None:
    stored = [*_ASKED, _T0, _activity("x0"), _T1, _activity("x1"), _user("u2")]
    posted = [*_ASKED, _T0, _user("u2"), _user("u3")]

    assert _ids(with_stored_activities(posted, stored)) == ["u1", "a1", "t0", "u2", "u3"]
