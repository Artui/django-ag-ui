from __future__ import annotations

import pytest
from ag_ui.core import AssistantMessage, FunctionCall, Message, ToolCall, ToolMessage, UserMessage

from django_ag_ui.agent.full_transcript import full_transcript
from django_ag_ui.agent.lend_stored_ids import lend_stored_ids
from django_ag_ui.constants import SENT_BY_TOOL_FIELD


def _user(message_id: str, content: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=content)


def _answer(message_id: str, content: str = "done") -> AssistantMessage:
    return AssistantMessage(id=message_id, role="assistant", content=content)


def _ids(messages: list[Message]) -> list[str]:
    return [message.id for message in messages]


_ROW: list[Message] = [
    _user("u1", "one"),
    _answer("a1"),
    _user("u2", "two"),
    _answer("a2"),
    _user("u3", "three"),
    _answer("a3"),
]


def _resumed(kept: list[Message], row: list[Message] = _ROW) -> list[Message]:
    return full_transcript(lend_stored_ids(kept, row), row)


def test_a_compacted_history_keeps_every_turn_of_the_row() -> None:
    kept: list[Message] = [_user("u3", "three"), _answer("fresh")]

    assert _ids(_resumed(kept)) == _ids(_ROW)


def test_identical_answers_bind_after_the_prompt_the_dump_keeps() -> None:
    # The kept answer would bind to the compacted-out a1 without the cursor moving past u3.
    kept: list[Message] = [_user("u1", "one"), _user("u3", "three"), _answer("fresh")]

    assert _ids(_resumed(kept)) == _ids(_ROW)


def test_with_no_row_the_dump_is_the_transcript() -> None:
    kept: list[Message] = [_user("u3", "three"), _answer("fresh")]

    assert _ids(_resumed(kept, [])) == ["u3", "fresh"]


def test_a_diverged_row_lends_nothing_and_keeps_the_dump() -> None:
    row: list[Message] = [_user("x1", "other"), _answer("x2", "elsewhere")]
    kept: list[Message] = [_user("u3", "three"), _answer("fresh")]

    assert _ids(_resumed(kept, row)) == ["u3", "fresh"]


def test_a_resume_of_an_older_run_drops_the_row_after_it() -> None:
    kept: list[Message] = [_user("u2", "two"), _answer("fresh")]

    assert _ids(_resumed(kept)) == ["u1", "a1", "u2", "a2"]


def test_an_edit_cut_ends_the_prefix_before_the_edited_prompt() -> None:
    kept: list[Message] = [_user("u1", "one"), _answer("fresh")]

    assert _ids(_resumed(kept)) == ["u1", "a1"]


def test_a_failed_source_runs_tail_follows_the_row() -> None:
    row: list[Message] = [*_ROW, _user("u4", "four")]
    kept: list[Message] = [_user("u4", "four"), _answer("partial", "half an answer")]

    assert _ids(_resumed(kept, row)) == [*_ids(row), "partial"]


def test_a_tail_message_the_row_already_holds_is_not_stored_twice() -> None:
    kept: list[Message] = [_user("u3", "three"), _answer("a1")]

    assert _ids(full_transcript(kept, _ROW)) == _ids(_ROW[:5])


def test_a_resubmitted_prompt_ends_the_row_just_before_it() -> None:
    # The kept history before an edited u3 may be only a pinned u1 and a summary.
    kept: list[Message] = [_user("u1", "one")]

    assert _ids(full_transcript(kept, _ROW, resubmitted={"u3"})) == ["u1", "a1", "u2", "a2"]


def test_a_new_turn_reusing_an_answers_id_is_not_an_edit() -> None:
    kept: list[Message] = [_user("u3", "three"), _answer("a3")]

    assert _ids(full_transcript(kept, _ROW, resubmitted={"a2"})) == _ids(_ROW)


def test_an_unsaved_run_follows_the_whole_row() -> None:
    kept: list[Message] = [_user("u1", "one"), _answer("older")]
    unsaved: list[Message] = [_user("u4", "four"), _answer("a4")]

    assert _ids(full_transcript(kept, _ROW, unsaved=unsaved)) == [*_ids(_ROW), "older", "u4", "a4"]
    assert _ids(full_transcript(kept, _ROW, unsaved=[])) == [*_ids(_ROW), "older"]
    assert _ids(full_transcript([], _ROW, unsaved=[_ROW[0], *unsaved])) == [
        *_ids(_ROW),
        "u4",
        "a4",
    ]


def test_a_resubmitted_prompt_ends_the_row_whatever_was_unsaved() -> None:
    unsaved: list[Message] = [_user("u4", "four")]

    cut = full_transcript([], _ROW, resubmitted={"u2"}, unsaved=unsaved)

    assert _ids(cut) == ["u1", "a1"]


_CALL = ToolCall(id="c1", type="function", function=FunctionCall(name="look", arguments="{}"))


@pytest.mark.parametrize(
    "step",
    [
        AssistantMessage(id="fresh-call", role="assistant", tool_calls=[_CALL]),
        ToolMessage(id="fresh-result", role="tool", content="ok", tool_call_id="c1"),
    ],
    ids=["call", "result"],
)
def test_identical_answers_bind_after_the_tool_step_the_dump_keeps(step: Message) -> None:
    row: list[Message] = [
        _user("u1", "one"),
        _answer("a1"),
        _user("u2", "two"),
        AssistantMessage(id="k1", role="assistant", tool_calls=[_CALL]),
        ToolMessage(id="t1", role="tool", content="ok", tool_call_id="c1"),
        _answer("a2"),
    ]

    assert _ids(_resumed([step, _answer("fresh")], row))[-1] == "a2"


def test_every_message_a_tool_sent_in_a_row_follows_the_answer_it_came_with() -> None:
    sent = [
        AssistantMessage(
            id=f"m{n}", role="assistant", content="x", metadata={SENT_BY_TOOL_FIELD: True}
        )
        for n in (1, 2)
    ]
    row: list[Message] = [_user("u1", "one"), _answer("a1"), *sent]

    assert _ids(full_transcript([_user("u1", "one"), _answer("a1")], row)) == [
        "u1",
        "a1",
        "m1",
        "m2",
    ]
