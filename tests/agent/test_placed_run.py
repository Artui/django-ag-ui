from __future__ import annotations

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

from django_ag_ui.agent.placed_run import placed_run
from django_ag_ui.agent.stamp_connector_calls import CONNECTOR_FIELD
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.constants import (
    ENQUEUED_MESSAGES_ACTIVITY_TYPE,
    MCP_APPS_ACTIVITY_TYPE,
    SENT_BY_TOOL_FIELD,
)


def _user(message_id: str, content: str = "go on", *, by_tool: bool = False) -> UserMessage:
    metadata = {SENT_BY_TOOL_FIELD: True} if by_tool else None
    return UserMessage(id=message_id, role="user", content=content, metadata=metadata)


def _answer(message_id: str, content: str | None = "done", *calls: str) -> AssistantMessage:
    function = FunctionCall(name="look", arguments="{}")
    made = [ToolCall(id=call, type="function", function=function) for call in calls] or None
    return AssistantMessage(id=message_id, role="assistant", content=content, tool_calls=made)


def _result(message_id: str, call: str) -> ToolMessage:
    return ToolMessage(id=message_id, role="tool", content="ok", tool_call_id=call)


def _thought(message_id: str, content: str = "hm") -> ReasoningMessage:
    return ReasoningMessage(id=message_id, role="reasoning", content=content)


def _card(message_id: str, **content: object) -> ActivityMessage:
    return ActivityMessage(id=message_id, role="activity", activity_type="card", content=content)


def _note(message_id: str, text: str) -> ActivityMessage:
    return ActivityMessage(
        id=message_id,
        role="activity",
        activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content={"messages": [{"id": f"{message_id}-1", "role": "user", "content": text}]},
    )


def _placed(
    run: list[Message], row: list[Message], *earlier: Message, **prompts: SaidPrompt
) -> tuple[list[str], list[str] | None]:
    """The ids ``run`` is placed under, and those of what it adds where it has no place."""
    kept, unsaved = placed_run(run, row, earlier=earlier, prompts=prompts)
    return [m.id for m in kept], None if unsaved is None else [m.id for m in unsaved]


_ROW: list[Message] = [
    _user("u1"),
    _answer("a1"),
    _user("u2"),
    _answer("a2"),
    _answer("a3", "blue"),
    _user("u3"),
    _answer("a4"),
]


# --- A run that an id places ---


def test_an_answer_is_matched_from_the_end_of_its_own_turn() -> None:
    row = [_user("u1"), _answer("a1"), _note("n", "look"), _answer("a2"), _user("u2"), _answer("x")]

    assert _placed([_user("u1"), _answer("f")], row) == (["u1", "a2"], None)


def test_a_call_and_a_result_place_a_run_too() -> None:
    row = [_user("u1"), _answer("c", None, "c1"), _result("r", "c1"), _answer("a1"), *_ROW[2:]]

    assert _placed([_answer("f", None, "c1"), _answer("g")], row) == (["c", "a1"], None)
    assert _placed([_result("f", "c1"), _answer("g")], row) == (["r", "a1"], None)


def test_a_message_a_host_tool_sent_as_the_user_begins_no_turn() -> None:
    row = [_user("u1"), _user("sent", by_tool=True), _answer("a1"), _user("u2"), _answer("a2")]

    assert _placed([_user("u1"), _answer("f")], row) == (["u1", "a1"], None)


def test_each_kind_of_message_is_matched_in_its_own_order() -> None:
    row = [_user("u1"), _thought("t1"), _answer("a1"), _thought("t2"), _answer("a2", "do\nne")]
    run = [_user("u1"), _answer("f1"), _thought("f2"), _answer("f3"), _thought("f4", "other")]

    assert _placed(run, row) == (["u1", "a1", "t2", "a2", "f4"], None)


def test_an_answer_that_made_a_call_is_not_one_that_only_says_the_same() -> None:
    row = [_user("u1"), _answer("a1"), _answer("c", "done", "c1")]

    assert _placed([_user("u1"), _answer("f")], row) == (["u1", "a1"], None)


def test_an_activity_is_matched_by_its_type_and_content() -> None:
    row = [_user("u1"), _card("k1", n=1), _card("k2", n=2)]

    assert _placed([_user("u1"), _card("f", n=1)], row) == (["u1", "k1"], None)
    assert _placed([_user("u1"), _card("f", n=3)], row) == (["u1", "f"], None)


def test_a_view_is_matched_without_the_connector_stamp_only_the_row_has() -> None:
    def view(message_id: str, **stamp: object) -> ActivityMessage:
        return ActivityMessage(
            id=message_id,
            role="activity",
            activity_type=MCP_APPS_ACTIVITY_TYPE,
            content={"resourceUri": "ui://a", **stamp},
        )

    row = [_user("u1"), view("v1", **{CONNECTOR_FIELD: "notes"})]

    assert _placed([_user("u1"), view("f")], row) == (["u1", "v1"], None)


# --- A run that only what it says places ---


def test_a_run_with_no_id_left_is_the_one_turn_that_says_the_same() -> None:
    assert _placed([_answer("f", "blue")], _ROW) == (["a3"], None)
    assert _placed([_answer("f"), _answer("g", "blue")], _ROW) == (["a2", "a3"], None)


def test_a_run_that_two_turns_could_be_adds_only_what_neither_holds() -> None:
    assert _placed([_answer("f")], _ROW) == ([], [])
    assert _placed([_thought("e"), _answer("f"), _thought("g")], _ROW) == ([], ["g"])


def test_a_run_no_turn_says_is_added_whole() -> None:
    assert _placed([_answer("f", "red")], _ROW) == ([], ["f"])
    assert _placed([_answer("f", "blue"), _answer("g", "blue")], _ROW) == ([], ["f", "g"])


def test_a_turn_before_or_of_an_earlier_run_is_not_the_runs_own() -> None:
    assert _placed([_answer("f")], _ROW, _user("u2")) == (["a4"], None)
    assert _placed([_answer("f", "blue")], _ROW, _user("u2")) == ([], ["f"])


def test_a_run_that_answered_a_call_shares_the_turn_of_the_run_that_made_it() -> None:
    row = [*_ROW[:2], _user("u2"), _answer("c", None, "c1"), _result("r", "c1"), _answer("a2")]

    assert _placed([_answer("f")], row, _user("u2")) == (["a2"], None)


def test_a_note_tells_two_turns_that_answer_the_same() -> None:
    row = [_user("u1"), _note("n", "a note"), _answer("a1"), _user("u2"), _answer("a2")]

    assert _placed([_user("f", "a note"), _answer("g")], row) == (["n", "a1"], None)


def test_a_prompt_is_told_by_what_the_history_says_of_it() -> None:
    row = [_user("u1", "fix the bug"), _answer("a1")]
    run: list[Message] = [_user("f", "fix[...]"), _answer("g")]

    cut = SaidPrompt("f", "fix[...]", frozenset())
    assert _placed(run, row, f=cut) == (["u1", "a1"], None)
    typed = SaidPrompt("f", "fix[...]", frozenset(), shortened=False)
    assert _placed(run, row, f=typed) == ([], ["f", "g"])


def test_reasoning_tells_a_run_that_says_nothing() -> None:
    row = [_user("u1"), _thought("t1"), _answer("a1", None, "c1"), _user("u2"), _answer("a2")]

    assert _placed([_thought("f"), _answer("g", "")], row) == (["t1", "g"], None)
    assert _placed([_thought("f"), _answer("g")], row) == (["f", "a2"], None)


def test_a_row_that_opens_with_no_prompt_has_a_turn_before_the_first() -> None:
    assert _placed([_answer("f", "hello")], [_answer("a0", "hello"), *_ROW]) == (["a0"], None)
