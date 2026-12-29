from __future__ import annotations

import pytest
from ag_ui.core import AssistantMessage, FunctionCall, Message, ToolCall, ToolMessage, UserMessage

from django_ag_ui.agent.with_new_turn import with_new_turn


def _said(name: str) -> Message:
    """``u1`` a prompt, ``u1*`` its edit, ``A1`` an answer, ``c1`` a call and ``=c1`` its result."""
    if name.startswith("="):
        return ToolMessage(id=f"result-{name[1:]}", tool_call_id=name[1:], content="blue")
    if name.startswith("c"):
        call = ToolCall(id=name, function=FunctionCall(name="ask", arguments="{}"))
        return AssistantMessage(id=f"call-{name}", tool_calls=[call])
    if name.startswith("u"):
        return UserMessage(id=name.rstrip("*"), content=name)
    return AssistantMessage(id=name, content=name)


def _told(messages: list[Message]) -> str:
    return " ".join(str(message.content or message.id) for message in messages)


def _split(thread: str, turn: list[Message], waiting: str, *, resumes: bool = False) -> list[str]:
    held = [_said(name) for name in thread.split()]
    return [*map(_told, with_new_turn(held, turn, waiting={*waiting.split()}, resumes=resumes))]


_WAITS = "u1 A1 u2 c1"


@pytest.mark.parametrize(
    ("turn", "kept"),
    [
        pytest.param("u1* =c1", "u1* A1 u2 call-c1 | blue", id="beside-its-answer"),
        pytest.param("u1* u3", " | u1* u3", id="that-leaves-it-open"),
    ],
)
def test_an_edit_cuts_a_thread_that_waits_on_a_call_unless_the_call_is_answered(
    turn: str, kept: str
) -> None:
    posted = [_said(name) for name in turn.split()]

    assert " | ".join(_split(_WAITS, posted, "c1")) == kept


@pytest.mark.parametrize(
    ("waiting", "kept"),
    [
        pytest.param("c1", "u1* A1 u2 call-c1 | u3", id="it-waits-on"),
        pytest.param("", " | u1* u3", id="that-no-one-waits-on"),
    ],
)
def test_an_edit_sent_with_a_decision_keeps_the_thread_up_to_the_call(
    waiting: str, kept: str
) -> None:
    posted = [_said("u1*"), _said("u3")]

    assert " | ".join(_split(_WAITS, posted, waiting, resumes=True)) == kept


def test_a_result_is_added_only_where_its_call_is_open() -> None:
    posted = [_said("=c1"), _said("=c0")]

    assert _split(_WAITS, posted, "c1") == ["u1 A1 u2 call-c1", "blue"]


@pytest.mark.parametrize(
    "posted",
    [
        ToolMessage(id="u2", tool_call_id="c1", content="blue"),
        UserMessage(id="A1", content="u3"),
    ],
    ids=["a-result-named-as-a-prompt", "a-prompt-named-as-an-answer"],
)
def test_a_thread_is_cut_only_at_a_prompt_that_is_posted_again(posted: Message) -> None:
    kept, _ = _split(_WAITS, [posted], "c1")

    assert kept == "u1 A1 u2 call-c1"
