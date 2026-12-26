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
from django_ag_ui.agent.types.delivery import Delivery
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


def _step(message: Message) -> str:
    calls = [call.id for call in getattr(message, "tool_calls", None) or ()]
    return f"{message.id}({','.join(calls)})" if calls else message.id


def _steps(*args: list[Message], **options: object) -> list[str]:
    return [_step(message) for message in full_transcript(*args, **options)]


_TWO = _ROW[:2]
# A branch the row keeps: u5 was posted again, without the call that came before it.
_BRANCHED: list[Message] = [*_TWO, _user("u5", "five"), _answer("a9")]
_ENDED: list[Message] = [_user("u5", "five"), _result("r1", "x"), _answer("a5")]


def test_a_result_whose_call_the_row_lacks_brings_the_turn_of_the_call() -> None:
    asked: list[Message] = [
        _user("u4", "four"),
        _user("u4b", "and this"),
        _call("s0", "look"),
        _result("r0", "look"),
        _call("s1", "x"),
    ]
    turn = ["u4", "u4b", "s0(look)", "r0", "s1(x)"]

    assert _steps([*_TWO, *asked, *_ENDED], _BRANCHED) == [*_ids(_TWO), *turn, "u5", "r1", "a5"]
    earlier: list[Message] = [_user("u3", "three"), _answer("a3")]
    assert _steps([*_TWO, *earlier, *asked, *_ENDED], _BRANCHED) == [
        *_ids(_TWO),
        *turn,
        "u5",
        "r1",
        "a5",
    ]


@pytest.mark.parametrize(
    "metadata",
    [{SENT_BY_TOOL_FIELD: True}, {Delivery.KEY: Delivery("e1")}],
    ids=["sent", "enqueued"],
)
def test_what_a_tool_said_does_not_start_the_turn_of_a_call(metadata: dict[str, object]) -> None:
    told = UserMessage(id="t1", role="user", content="told", metadata=metadata)
    asked: list[Message] = [_user("u4", "four"), _call("s0", "look"), _result("r0", "look"), told]

    assert _steps([*_TWO, *asked, _call("s1", "x"), *_ENDED], _BRANCHED) == [
        *_ids(_TWO),
        "u4",
        "s0(look)",
        "r0",
        "t1",
        "s1(x)",
        "u5",
        "r1",
        "a5",
    ]


def test_a_call_whose_prompt_the_row_holds_follows_that_prompt() -> None:
    row: list[Message] = [*_TWO, _answer("other"), _user("u4", "four"), _user("u5", "five")]
    kept: list[Message] = [*_TWO, _call("s1", "x"), _user("u4", "four"), *_ENDED]

    assert _steps(kept, row) == ["u1", "a1", "s1(x)", "other", "u4", "u5", "r1", "a5"]


def test_a_call_a_compacted_history_starts_with_goes_before_what_followed_it() -> None:
    assert _steps([_call("s1", "x"), *_ENDED], _BRANCHED) == [
        *_ids(_TWO),
        "s1(x)",
        "u5",
        "r1",
        "a5",
    ]


def test_a_step_of_several_calls_comes_back_once_with_each_of_their_results() -> None:
    asked: list[Message] = [_user("u4", "four"), _call("s1", "x", "y", "z"), _result("ry", "y")]
    ended: list[Message] = [_user("u5", "five"), _result("rz", "z"), *_ENDED[1:]]

    assert _steps([*_TWO, *asked, *ended], _BRANCHED) == [
        *_ids(_TWO),
        "u4",
        "s1(x,y,z)",
        "ry",
        "u5",
        "rz",
        "r1",
        "a5",
    ]


@pytest.mark.parametrize("held", ["s1", "s9"])
def test_a_step_the_row_holds_in_part_gets_only_the_calls_it_lacks(held: str) -> None:
    row: list[Message] = [_user("u4", "four"), _call(held, "y"), _result("ry", "y"), _ENDED[0]]
    step = _call("s1", "x", "y", "z")
    kept: list[Message] = [row[0], step, _result("ry", "y"), _result("rz", "z"), *_ENDED]

    assert _steps(kept, row) == ["u4", f"{held}(y,x,z)", "rz", "ry", "u5", "r1", "a5"]


def test_a_step_the_row_holds_without_its_calls_gets_them() -> None:
    row: list[Message] = [_user("u4", "four"), _answer("s1"), _ENDED[0]]

    assert _steps([row[0], _call("s1", "x"), *_ENDED], row) == ["u4", "s1(x)", "u5", "r1", "a5"]


def test_a_result_whose_call_the_row_holds_brings_nothing() -> None:
    row: list[Message] = [_user("u4", "four"), _call("s9", "x"), _user("u5", "five")]

    assert _steps([row[0], _call("s1", "x"), *_ENDED], row) == ["u4", "s9(x)", "u5", "r1", "a5"]


def test_a_turn_that_starts_with_a_result_brings_the_turn_of_its_call_too() -> None:
    older: list[Message] = [_user("u2", "two"), _call("s0", "w"), _user("u3", "three")]
    row: list[Message] = [*_TWO, _user("u3", "three"), _user("u5", "five")]

    assert _steps([*_TWO, *older, _result("r0", "w"), _call("s1", "x"), *_ENDED], row) == [
        *_ids(_TWO),
        "u2",
        "s0(w)",
        "u3",
        "r0",
        "s1(x)",
        "u5",
        "r1",
        "a5",
    ]


@pytest.mark.parametrize("options", [{}, {"unsaved": [_user("u6", "six")], "named": {"u6"}}])
def test_a_result_whose_call_nothing_holds_is_dropped(options: dict[str, object]) -> None:
    added = ["u6"] if options else []

    assert _steps([*_TWO, *_ENDED], _TWO, **options) == [*_ids(_TWO), "u5", "a5", *added]


def test_a_lone_result_the_row_already_holds_stays_as_it_is() -> None:
    row: list[Message] = [*_TWO, _result("r1", "x"), _answer("a5")]
    kept: list[Message] = [*_TWO, _user("u4", "four"), _call("s1", "x"), *row[2:]]

    assert _steps(kept, row) == _ids(row)
    assert _steps(_TWO, row, unsaved=[]) == _ids(row)


def test_a_call_that_comes_back_does_not_bring_a_result_the_row_holds() -> None:
    row: list[Message] = [*_TWO, _result("ry", "y"), _user("u5", "five")]
    kept: list[Message] = [*_TWO, _user("u4", "four"), _call("s1", "x", "y"), row[2], *_ENDED]

    assert _steps(kept, row) == [*_ids(_TWO), "u4", "s1(x,y)", "ry", "u5", "r1", "a5"]
