from __future__ import annotations

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    FunctionCall,
    ImageInputContent,
    InputContentUrlSource,
    Message,
    TextInputContent,
    ToolCall,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.full_transcript import full_transcript
from django_ag_ui.agent.lend_stored_ids import lend_stored_ids
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE, SENT_BY_TOOL_FIELD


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


def _after(row: list[Message], *unsaved: Message, named: tuple[str, ...] = ()) -> list[str]:
    """The ids an unsaved run adds to ``row``."""
    return _ids(full_transcript([], row, unsaved=unsaved, named=named))[len(row) :]


def test_an_unsaved_prompt_that_lost_its_id_is_the_stored_one_that_reads_the_same() -> None:
    row: list[Message] = [*_ROW, _user("u4", "four")]

    assert _after(row, _user("fresh", "four"), _user("u5", "five")) == ["u5"]
    # Each stored prompt accounts for one copy, and a prompt with its own id was typed again.
    assert _after(row, _user("fresh", "four"), _user("more", "four")) == ["more"]
    assert _after(row, _user("u5", "four"), named=("u5",)) == ["u5"]


def test_a_stored_prompt_before_what_the_history_shares_with_the_row_is_no_match() -> None:
    # "one" came before u3, so the prompt after u3 that reads the same was typed later.
    assert _after(_ROW, _user("u3", "three"), _user("fresh", "one")) == ["fresh"]


def test_an_idless_prompt_before_a_stored_message_was_stored_with_it() -> None:
    history: list[Message] = [_user("fresh", "said otherwise"), _user("u3", "three")]

    assert _after(_ROW, *history) == []
    assert _after(_ROW, *history, named=("fresh",)) == ["fresh"]


def test_a_shortened_prompt_is_the_stored_one_it_starts() -> None:
    row: list[Message] = [_user("u1", "a long question")]

    assert _after(row, _user("fresh", "a long[...]")) == []
    assert _after(row, _user("fresh", "a long")) == ["fresh"]
    assert _after(row, _user("fresh", "a short[...]")) == ["fresh"]


def test_a_prompt_without_text_is_the_stored_one_that_holds_the_same() -> None:
    def shown(message_id: str, name: str) -> Message:
        source = InputContentUrlSource(type="url", value=f"https://example.com/{name}.png")
        image = ImageInputContent(type="image", source=source)
        return UserMessage(id=message_id, role="user", content=[image])

    assert _after([shown("u1", "a")], shown("fresh", "a")) == []
    assert _after([shown("u1", "a")], shown("fresh", "b")) == ["fresh"]
    assert _after([_user("u1", "a question")], _user("fresh", "[...]")) == ["fresh"]
    assert _after([_user("u1", "[...]")], _user("fresh", "[...]")) == []


def test_a_prompt_with_a_file_is_matched_by_its_text() -> None:
    image = ImageInputContent(
        type="image", source=InputContentUrlSource(type="url", value="https://example.com/a.png")
    )
    content = [TextInputContent(type="text", text="look"), image]
    row: list[Message] = [UserMessage(id="u1", role="user", content=content)]

    assert _after(row, _user("fresh", "look")) == []


def _enqueued(entry: object, activity_type: str = ENQUEUED_MESSAGES_ACTIVITY_TYPE) -> Message:
    return ActivityMessage(
        id="act", role="activity", activity_type=activity_type, content={"messages": [entry]}
    )


_NOTE = {"id": "n1", "role": "user", "content": "a note"}


@pytest.mark.parametrize(
    ("stored", "added"),
    [
        (_enqueued(_NOTE), []),
        (_enqueued({**_NOTE, "role": "assistant"}), ["fresh"]),
        (_enqueued({**_NOTE, "content": None}), ["fresh"]),
        (_enqueued({**_NOTE, "id": ["n1"]}), ["fresh"]),
        (_enqueued("a note"), ["fresh"]),
        (_enqueued(_NOTE, "a_card"), ["fresh"]),
    ],
)
def test_an_enqueued_prompt_is_matched_in_its_activity(stored: Message, added: list[str]) -> None:
    assert _after([stored], _user("fresh", "a no[...]")) == added


def test_an_enqueued_prompt_is_matched_by_the_id_of_its_entry() -> None:
    assert _after([_enqueued(_NOTE)], _user("n1", "a note"), named=("n1",)) == []
    assert _after([_enqueued(_NOTE)], _user("n2", "a note"), named=("n2",)) == ["n2"]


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


def _call(message_id: str, *calls: str) -> AssistantMessage:
    function = FunctionCall(name="pick", arguments="{}")
    made = [ToolCall(id=call, type="function", function=function) for call in calls]
    return AssistantMessage(id=message_id, role="assistant", tool_calls=made)


def _result(message_id: str, call: str) -> ToolMessage:
    return ToolMessage(id=message_id, role="tool", tool_call_id=call, content="1")


def _note(message_id: str, text: str) -> ActivityMessage:
    content = {"messages": [{"id": f"{message_id}-1", "role": "user", "content": text}]}
    return ActivityMessage(
        id=message_id,
        role="activity",
        activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content=content,
    )


_MARKED = UserMessage(id="t1", role="user", content="sent", metadata={SENT_BY_TOOL_FIELD: True})
# The turn that called a server's tool and a browser's, and what the server's left beside it.
_ASKED: list[Message] = [
    *_ROW,
    _note("n1", "a note"),
    _call("a4", "server", "browser"),
    _result("r1", "server"),
    ActivityMessage(id="chart", role="activity", activity_type="chart", content={}),
    _MARKED,
]
_LATER: list[Message] = [_result("r2", "browser"), _answer("a5")]


@pytest.mark.parametrize("later", [[], _LATER, [_user("u5", "five"), _answer("a5")]])
def test_a_resume_that_answers_a_call_keeps_the_row_to_what_the_call_left(
    later: list[Message],
) -> None:
    row = [*_ASKED, *later]

    assert _ids(full_transcript(_ROW, row, answered={"browser"})) == _ids(_ASKED)
    assert _ids(full_transcript(_ROW, row, answered={"elsewhere"})) == _ids(_ROW)
    assert _ids(full_transcript(_ROW, row, answered={"browser"}, unsaved=[])) == _ids(_ASKED)


def test_a_late_answer_does_not_cut_the_turns_the_history_holds() -> None:
    row: list[Message] = [_user("u0", "zero"), _call("a0", "browser"), *_ROW]

    assert _ids(full_transcript(_ROW, row, answered={"browser"})) == _ids(row)


def test_a_late_answer_keeps_the_whole_row_where_a_run_was_never_saved() -> None:
    kept: list[Message] = [_user("u6", "six")]
    row = [*_ASKED, *_LATER]

    after = full_transcript([], row, answered={"browser"}, unsaved=kept, named={"u6"})

    assert _ids(after) == [*_ids(row), "u6"]


def test_a_note_before_the_answered_call_is_not_added_after_it() -> None:
    kept: list[Message] = [*_ROW, _user("fresh", "a note"), _user("other", "elsewhere")]

    assert _ids(full_transcript(kept, _ASKED, answered={"browser"})) == [*_ids(_ASKED), "other"]
    named = full_transcript(kept, _ASKED, answered={"browser"}, named={"fresh"})
    assert _ids(named) == [*_ids(_ASKED), "fresh", "other"]


def test_a_prompt_asked_again_with_an_answer_leaves_one_result() -> None:
    row: list[Message] = [*_ASKED, _result("r2", "browser"), _user("u5", "five")]

    cut = full_transcript(_ROW, row, resubmitted={"r3", "u5"}, answered={"browser"})

    assert _ids(cut) == _ids(_ASKED)


def test_a_row_is_kept_whole_where_nothing_was_unsaved_or_answered() -> None:
    assert _ids(full_transcript([], _ROW, unsaved=[])) == _ids(_ROW)


def test_a_row_the_history_shares_nothing_with_keeps_no_tools_message() -> None:
    assert _ids(full_transcript([_user("x", "other")], [_MARKED, *_ROW])) == ["x"]


def test_a_note_after_the_result_a_history_ends_at_stays_and_a_view_does_not() -> None:
    kept: list[Message] = [_user("u1", "one"), _call("a1", "server"), _result("r1", "server")]
    view = ActivityMessage(id="chart", role="activity", activity_type="chart", content={})
    notes = [_note("n1", "a note"), _note("n2", "another")]

    assert _ids(full_transcript(kept, [*kept, *notes, _user("u2", "two")])) == [
        *_ids(kept),
        "n1",
        "n2",
    ]
    assert _ids(full_transcript(kept, [*kept, *notes, _answer("a2")])) == [*_ids(kept), "n1", "n2"]
    assert _ids(full_transcript(kept, [*kept, view, *notes])) == _ids(kept)


def test_what_a_tool_left_after_an_answer_stays_without_the_note_the_model_answered() -> None:
    row: list[Message] = [*_ROW, _MARKED, _note("n1", "a note"), _answer("a9")]

    assert _ids(full_transcript(_ROW, row)) == [*_ids(_ROW), "t1"]
    assert _ids(full_transcript(_ROW, row[:-1])) == _ids(row[:-1])
