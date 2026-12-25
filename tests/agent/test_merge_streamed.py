from __future__ import annotations

from typing import Any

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

from django_ag_ui.agent.merge_streamed import merge_streamed
from django_ag_ui.agent.stamp_connector_calls import CONNECTOR_FIELD
from django_ag_ui.constants import MCP_APPS_ACTIVITY_TYPE


def _said(message_id: str, text: str | None = None, *calls: str) -> AssistantMessage:
    function = FunctionCall(name="look", arguments="{}")
    made = [ToolCall(id=call, type="function", function=function) for call in calls]
    return AssistantMessage(id=message_id, role="assistant", content=text, tool_calls=made or None)


def _result(message_id: str, call: str) -> ToolMessage:
    return ToolMessage(id=message_id, role="tool", tool_call_id=call, content="ok")


def _thought(message_id: str, text: str) -> ReasoningMessage:
    return ReasoningMessage(id=message_id, role="reasoning", content=text)


def _drawn(message_id: str, **content: Any) -> ActivityMessage:
    return ActivityMessage(
        id=message_id, role="activity", activity_type=MCP_APPS_ACTIVITY_TYPE, content=content
    )


def _short(messages: list[Message]) -> list[tuple[str, Any]]:
    return [(m.id, m.content) for m in messages]


@pytest.mark.parametrize("kept", range(7))
def test_what_a_dump_lacks_is_added_in_streamed_order(kept: int) -> None:
    streamed: list[Message] = [
        _thought("s1", "hm"),
        _said("s2", "look", "c1"),
        _result("s3", "c1"),
        _drawn("s4", card=1),
        _said("s5", "done"),
        _said("s6", "done"),
    ]
    dumped = [m.model_copy(update={"id": f"d{i}"}) for i, m in enumerate(streamed)][kept:]

    assert merge_streamed(dumped, streamed) == streamed


def test_the_middle_a_dump_lost_goes_back_where_it_was() -> None:
    streamed: list[Message] = [_said("s1", "one"), _said("s2", "two"), _said("s3", "three")]

    merged = merge_streamed([_said("d1", "one"), _said("d3", "three")], streamed)

    assert merged == streamed


def test_a_dumped_message_that_never_streamed_keeps_its_place_and_id() -> None:
    withheld, streamed = _thought("d1", "hm"), [_said("s1", "one"), _said("s2", "two")]

    merged = merge_streamed([withheld, _said("d2", "two"), _said("d3", "odd")], streamed)

    assert _short(merged) == [("s1", "one"), ("d1", "hm"), ("s2", "two"), ("d3", "odd")]


def test_reasoning_with_no_streamed_message_after_it_goes_at_the_end() -> None:
    withheld, streamed = _thought("d2", "hm"), [_said("s1", "one"), _said("s2", "two")]

    merged = merge_streamed([_said("d1", "one"), withheld], streamed)

    assert _short(merged) == [("s1", "one"), ("s2", "two"), ("d2", "hm")]


def test_a_repeated_answer_is_the_newest_one_that_reads_the_same() -> None:
    streamed: list[Message] = [_said("s1", "done"), _result("s2", "c1"), _said("s3", "done")]
    cited = AssistantMessage(id="d", role="assistant", content="done", metadata={"cited": True})

    merged = merge_streamed([cited], streamed)

    assert [(m.id, m.metadata) for m in merged] == [
        ("s1", None),
        ("s2", None),
        ("s3", cited.metadata),
    ]


def test_an_answer_that_ends_like_a_kept_one_is_added() -> None:
    streamed: list[Message] = [_said("s1", "done"), _said("s2", "not done")]

    assert merge_streamed([_said("d1", "done")], streamed) == streamed


@pytest.mark.parametrize("joined", ["one\ntwo", "onetwo"])
def test_texts_the_dump_joins_are_not_added_again(joined: str) -> None:
    streamed: list[Message] = [_said("s0", "cut"), _said("s1", "one"), _said("s2", "two")]

    merged = merge_streamed([_said("d1", joined)], streamed)

    assert _short(merged) == [("s0", "cut"), ("d1", joined)]


def test_a_text_the_dump_splits_is_not_added_again() -> None:
    streamed: list[Message] = [_said("s0", "cut"), _said("s1", "one\ntwo")]

    merged = merge_streamed([_said("d1", "one"), _said("d2", "two")], streamed)

    assert _short(merged) == [("s0", "cut"), ("d1", "one"), ("d2", "two")]


def test_a_text_that_streamed_with_calls_is_kept_where_only_the_calls_are_left() -> None:
    streamed: list[Message] = [_said("s1", "interim", "c1"), _result("s2", "c1")]
    calls, result = _said("d2", None, "c1"), _result("d3", "c1")

    assert merge_streamed([calls, result], streamed) == streamed
    apart = merge_streamed([_said("d1", "interim"), calls, result], streamed)
    assert _short(apart) == [("s1", "interim"), ("d2", None), ("s2", "ok")]


def test_calls_cut_from_beside_a_kept_text_come_back_without_it() -> None:
    streamed: list[Message] = [_said("s1", "interim", "c1"), _result("s2", "c1")]

    merged = merge_streamed([_said("d1", "interim")], streamed)

    assert [(m.role, m.content) for m in merged] == [
        ("assistant", "interim"),
        ("assistant", None),
        ("tool", "ok"),
    ]
    assert len({m.id for m in merged}) == 3


def test_calls_with_no_streamed_id_of_their_own_keep_the_dumped_one_or_get_one() -> None:
    streamed: list[Message] = [_said("", None, "c1")]

    assert merge_streamed([_said("d1", None, "c1")], streamed)[0].id == "d1"
    assert merge_streamed([], streamed)[0].id


def test_a_drawing_keeps_the_stamp_it_streamed_with() -> None:
    streamed: list[Message] = [_drawn("s1", card=1, **{CONNECTOR_FIELD: "crm"})]

    assert merge_streamed([_drawn("d1", card=1)], streamed) == streamed
    foreign: list[Message] = [_drawn("d1", card=2), UserMessage(id="u", role="user", content="x")]
    assert merge_streamed(foreign, streamed) == [*foreign, *streamed]


def test_a_result_that_says_nothing_keeps_what_the_dump_says() -> None:
    dumped = ToolMessage(id="d1", role="tool", tool_call_id="c1", content="")

    [merged] = merge_streamed([dumped], [_result("s1", "c1")])

    assert (merged.id, merged.content) == ("s1", "")


def test_a_call_keeps_the_text_the_dump_has_for_it() -> None:
    [merged] = merge_streamed([_said("d1", "one\ntwo", "c1")], [_said("s1", "onetwo", "c1")])

    assert (merged.id, merged.content) == ("s1", "one\ntwo")
