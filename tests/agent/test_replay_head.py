from __future__ import annotations

import json
import signal
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.messages_before_run import messages_before_run
from django_ag_ui.agent.replay_head import replay_head

_S = {"subagentRunId": "s1"}
_TR2 = "tr2"

# A run whose subagent opens a step, reasons, speaks and calls a tool, around parent work.
SUBAGENT_RUN: list[dict[str, Any]] = [
    {"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"},
    {"type": "STEP_STARTED", "stepName": "plan"},
    {"type": "SUBAGENT_STARTED", "subagentRunId": "s1", "name": "helper"},
    {"type": "STEP_STARTED", "stepName": "plan", **_S},
    {"type": "REASONING_START", "messageId": "rs", **_S},
    {"type": "REASONING_MESSAGE_START", "messageId": "rs", "role": "reasoning", **_S},
    {"type": "REASONING_MESSAGE_CONTENT", "messageId": "rs", "delta": "hmm", **_S},
    {"type": "REASONING_MESSAGE_END", "messageId": "rs", **_S},
    {"type": "REASONING_END", "messageId": "rs", **_S},
    {"type": "TEXT_MESSAGE_START", "messageId": "m1", "role": "assistant", **_S},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "Look", **_S},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "ing", **_S},
    {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "find", **_S},
    {"type": "TOOL_CALL_ARGS", "toolCallId": "c1", "delta": '{"q":', **_S},
    {"type": "TOOL_CALL_ARGS", "toolCallId": "c1", "delta": ' "x"}', **_S},
    {"type": "TOOL_CALL_END", "toolCallId": "c1", **_S},
    {"type": "TEXT_MESSAGE_END", "messageId": "m1", **_S},
    {"type": "TOOL_CALL_RESULT", "messageId": "tr1", "toolCallId": "c1", "content": "x", **_S},
    {"type": "STEP_FINISHED", "stepName": "plan", **_S},
    {"type": "SUBAGENT_FINISHED", "subagentRunId": "s1"},
    {"type": "SUBAGENT_STARTED", "subagentRunId": "s2", "name": "failing"},
    {"type": "SUBAGENT_ERROR", "subagentRunId": "s2", "message": "no"},
    {"type": "TOOL_CALL_START", "toolCallId": "c2", "toolCallName": "ask", "parentMessageId": "a2"},
    {"type": "TOOL_CALL_ARGS", "toolCallId": "c2", "delta": "{}"},
    {"type": "TOOL_CALL_END", "toolCallId": "c2"},
    {"type": "TOOL_CALL_RESULT", "messageId": _TR2, "toolCallId": "c2", "content": "ok"},
    {"type": "TOOL_CALL_START", "toolCallId": "c3", "toolCallName": "ask", "parentMessageId": _TR2},
    {"type": "TOOL_CALL_END", "toolCallId": "c3"},
    {"type": "STEP_FINISHED", "stepName": "plan"},
    {"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"},
]

# Runs 0.130.0 logged: the thread posted, its row, and what the published client then held.
_LOGS = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "replay_logs_of_0_130_0.json").read_text()
)


def log_of(events: list[dict[str, Any]]) -> list[RunLogEntry]:
    now = datetime.now(UTC)
    return [RunLogEntry(seq=i, event=e, created_at=now) for i, e in enumerate(events, 1)]


class _Client(ClientFold):
    """The fold with what each message says: its text and its calls' arguments."""

    def add(self, event: dict[str, Any]) -> None:
        super().add(event)
        kind = event.get("type")
        if kind == "TOOL_CALL_ARGS":
            for asker in self.messages:
                for call in asker.get("toolCalls") or ():
                    if call["id"] == event["toolCallId"]:
                        told = call["function"]["arguments"] + event["delta"]
                        call["function"] = {**call["function"], "arguments": told}
        elif kind in ("TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT") and (
            message := self.held(event["messageId"])
        ):
            message["content"] = (message.get("content") or "") + event["delta"]


def _says(messages: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Each message's id, role and content, then each call's id and arguments."""
    return [
        (
            m.get("id"),
            m["role"],
            m.get("content") or "",
            *((c["id"], c["function"]["arguments"]) for c in m.get("toolCalls") or ()),
        )
        for m in messages
    ]


def _replayed(
    log: list[RunLogEntry], stored: list[dict[str, Any]], thread: list[dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """What the replay's snapshot holds, and what its events then leave a client with."""
    before = deepcopy((stored, [entry.event for entry in log]))
    if thread is None:
        thread = messages_before_run(log, stored)
    (started, snapshot), held = replay_head(log, thread)
    client = _Client(deepcopy(snapshot["messages"]))
    for entry in log[1:]:
        client.add(held.sent(entry.event))
    assert started["type"] == "RUN_STARTED"
    assert "input" not in started
    assert (stored, [entry.event for entry in log]) == before
    return snapshot["messages"], client.messages


def _run(*events: dict[str, Any], echoed: list[dict[str, Any]] | None = None) -> list[RunLogEntry]:
    posted = {} if echoed is None else {"input": {"messages": echoed}}
    return log_of([{**SUBAGENT_RUN[0], **posted}, *events])


def _user(message_id: str = "u1") -> dict[str, Any]:
    return {"id": message_id, "role": "user", "content": "hi"}


def _said(message_id: str, **more: Any) -> dict[str, Any]:
    return {"id": message_id, "role": "assistant", "content": "said", **more}


def _asking(message_id: str, *calls: str, **more: Any) -> dict[str, Any]:
    function = {"name": "ask", "arguments": "{}"}
    made = [{"id": call, "type": "function", "function": function} for call in calls]
    return {"id": message_id, "role": "assistant", "toolCalls": made, **more}


def _drawing(message_id: str, content: Any = None) -> dict[str, Any]:
    drawn = {"id": message_id, "role": "activity", "activityType": "chart"}
    return drawn | {"content": content or {"n": 1}}


def _text(message_id: str, **more: Any) -> dict[str, Any]:
    return {"type": "TEXT_MESSAGE_START", "messageId": message_id, "role": "assistant", **more}


def _thought(message_id: str) -> dict[str, Any]:
    return {"type": "REASONING_MESSAGE_START", "messageId": message_id, "role": "reasoning"}


def _call(call_id: str, **more: Any) -> dict[str, Any]:
    return {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "ask", **more}


def _answer(message_id: str, call_id: str) -> dict[str, Any]:
    event = {"type": "TOOL_CALL_RESULT", "messageId": message_id, "toolCallId": call_id}
    return event | {"content": "ok"}


def _draw(message_id: str, content: Any = None, **more: Any) -> dict[str, Any]:
    event = {"type": "ACTIVITY_SNAPSHOT", "messageId": message_id, "activityType": "chart"}
    return event | {"content": content or {"n": 1}, **more}


@pytest.mark.parametrize("shape", _LOGS)
def test_a_run_replays_from_the_thread_its_log_keeps_to_what_the_client_held(shape: str) -> None:
    case = _LOGS[shape]
    log = log_of(case["log"])

    for stored in (case["row"], case["held"], []):
        _, held = _replayed(log, stored, case["posted"])
        assert _says(held) == _says(case["held"])


# The row lacked something as these began, or keeps too little of them once they are saved.
_SHORT_AT_FIRST = ("answer-row", "thought-drawn-over", "j", "added-text")
_SHORT_ONCE_SAVED = ("e", "unanswered-call", "thought-drawn-over", "j", "added-text")


@pytest.mark.parametrize("shape", _LOGS)
def test_a_log_an_older_release_wrote_replays_from_the_stored_row(shape: str) -> None:
    case = _LOGS[shape]
    log, due = log_of(case["log"]), _says(case["held"])

    _, at_first = _replayed(log, case["row"], None)
    _, once_saved = _replayed(log, case["held"], None)

    assert (_says(at_first) == due) is (shape not in _SHORT_AT_FIRST)
    assert (_says(once_saved) == due) is (shape not in _SHORT_ONCE_SAVED)


def test_the_snapshot_owns_every_drawing_and_says_nothing_of_the_runs_input() -> None:
    log = _run(_text("m1"), echoed=[_user()])
    before = deepcopy([entry.event for entry in log])

    [started, snapshot], _ = replay_head(log, [_user()])

    assert started == SUBAGENT_RUN[0]
    assert snapshot == {
        "type": "MESSAGES_SNAPSHOT",
        "messages": [_user()],
        "metadata": {"@ag-ui/client": {"authoritativeActivityTypes": None}},
    }
    assert [entry.event for entry in log] == before


def _ids(messages: list[dict[str, Any]]) -> list[Any]:
    return [m.get("id") for m in messages]


def _reasoning(message_id: str, content: str = "") -> dict[str, Any]:
    return {"id": message_id, "role": "reasoning", "content": content}


def _result(message_id: str, call_id: str) -> dict[str, Any]:
    return {"id": message_id, "role": "tool", "toolCallId": call_id, "content": "ok"}


def _more(message_id: str, text: str = "said") -> dict[str, Any]:
    return {"type": "TEXT_MESSAGE_CONTENT", "messageId": message_id, "delta": text}


_EARLIER = [{"id": "u0", "role": "user", "content": "before"}, _drawing("e1", {"n": 0})]
_OWN = [_said("m1"), _drawing("c1")]


# From here on, logs of an older release: ``thread`` is ``None`` and the stored row is read.


@pytest.mark.parametrize(
    "echoed", [[_user()], [], [*_EARLIER, _user()]], ids=["new turn", "nothing", "whole thread"]
)
def test_an_older_logs_own_drawing_replays_where_the_run_drew_it(
    echoed: list[dict[str, Any]],
) -> None:
    log = _run(_text("m1"), _more("m1"), _draw("c1"), _draw("e1", {"n": 9}), echoed=echoed)

    opening, held = _replayed(log, [*_EARLIER, _user(), *_OWN], None)

    assert opening == [*_EARLIER, _user()]
    assert held == [_EARLIER[0], _drawing("e1", {"n": 9}), _user(), *_OWN]


@pytest.mark.parametrize(
    ("start", "written"),
    [
        (_text("m1"), _said("m1")),
        (_thought("m1"), _reasoning("m1", "hm")),
        (_answer("m1", "k1"), _result("m1", "k1")),
    ],
    ids=["text", "reasoning", "result"],
)
def test_an_older_run_that_echoed_nothing_is_known_by_the_first_message_it_streamed(
    start: dict[str, Any], written: dict[str, Any]
) -> None:
    log = _run(start, _draw("c1"), echoed=[])

    _, held = _replayed(log, [*_EARLIER, written, _drawing("c1")], None)

    assert _ids(held) == ["u0", "e1", "m1", "c1"]


@pytest.mark.parametrize("echoed", [[_user()], [*_EARLIER, _user()]], ids=["new turn", "thread"])
def test_an_older_run_that_only_draws_is_known_by_the_turn_it_echoed(echoed: list[Any]) -> None:
    log = _run(_draw("c1"), echoed=echoed)

    opening, held = _replayed(log, [*_EARLIER, _user(), _drawing("c1")], None)

    assert opening == [*_EARLIER, _user()]
    assert _ids(held) == ["u0", "e1", "u1", "c1"]


def test_an_older_runs_echoed_turn_is_added_to_a_row_that_lacks_it() -> None:
    log = _run(_thought("g1"), echoed=[_user("u1"), _user("u2")])

    opening, _ = _replayed(log, [_user("u1")], None)

    assert opening == [_user("u1"), _user("u2"), _reasoning("g1")]


def test_a_stored_message_with_no_id_does_not_mark_where_the_new_turn_begins() -> None:
    stored = [{"role": "user", "content": "q"}, _drawing("e1"), _said("m1")]
    log = _run(_draw("e1", {"n": 9}), _text("m1"), echoed=[{"role": "user", "content": "q2"}])

    opening, held = _replayed(log, stored, None)

    assert opening == stored[:2]
    assert _ids(held) == [None, "e1", "m1"]


def test_an_older_resumes_own_drawing_replays_after_the_result_it_resumed_on() -> None:
    result = _result("t1", "k1")
    log = _run(_text("m1"), _more("m1"), _draw("c1"), echoed=[result])

    opening, held = _replayed(log, [*_EARLIER, result, *_OWN], None)

    assert opening == [*_EARLIER, result]
    assert held == [*_EARLIER, result, *_OWN]


def test_a_row_that_kept_the_text_an_older_run_drew_over_opens_with_that_text() -> None:
    stored = [_said("a1"), _user(), _said("m1")]
    log = _run(_call("k1", parentMessageId="a1"), _draw("a1"), _text("m1"), echoed=[_user()])

    opening, held = _replayed(log, stored, None)

    assert opening == stored[:2]
    assert _ids(held) == ["a1", "u1", "m1"]


def test_an_earlier_drawing_an_older_run_redrew_uncalled_opens_as_that_drawing() -> None:
    stored = [_drawing("c1"), _user(), _said("m1")]

    opening, _ = _replayed(_run(_draw("c1"), _text("m1"), echoed=[_user()]), stored, None)

    assert opening == stored[:2]


def test_a_drawing_no_call_of_an_older_run_named_opens_as_the_row_holds_it() -> None:
    uncalled = _drawing("d1", {"n": 2})
    stored = [_drawing("c0") | _S, uncalled, _asking("k2", "k2", **_S), _user("u9")]
    log = _run(_call("k2", parentMessageId="c0", **_S), _draw("d1", {"n": 2}), _draw("c0", **_S))

    assert uncalled in _replayed(log, stored, None)[0]


@pytest.mark.parametrize("named", [{}, {"messageId": ["a1"]}], ids=["no id", "a list"])
def test_a_drawing_with_no_usable_id_in_an_older_saved_run_leaves_the_replay_standing(
    named: dict[str, Any],
) -> None:
    drawing = {"type": "ACTIVITY_SNAPSHOT", "activityType": "chart", "content": {}} | named
    stored = [_user(), _said("m1")]

    opening, held = _replayed(_run(_text("m1"), drawing, echoed=[_user()]), stored, None)

    assert opening == [_user()]
    assert _ids(held) == ["u1", "m1"]


@pytest.mark.parametrize("too_deep", [False, True], ids=["a missing path", "content too deep"])
def test_a_patch_that_cannot_be_applied_leaves_an_older_logs_drawing_to_its_row(
    too_deep: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gives_up(*_: object) -> None:
        raise RecursionError

    if too_deep:
        monkeypatch.setattr(
            sys.modules[messages_before_run.__module__], "apply_json_patch", gives_up
        )
    patch = {"type": "ACTIVITY_DELTA", "messageId": "c1", "activityType": "chart"}
    patch |= {"patch": [{"op": "remove", "path": "/missing"}]}
    stored = [_user(), _drawing("c1")]

    opening, held = _replayed(_run(_draw("c1"), patch, echoed=[_user()]), stored, None)

    assert opening == [_user()]
    assert held == stored


def test_an_answer_to_a_call_two_stored_messages_hold_goes_to_the_unanswered_one() -> None:
    stored = [_user("u0"), _asking("a0", "k0"), _asking("a1", "k0"), _result("k0-r", "k0")]
    log = _run(_answer("k0-later", "k0"), _draw("c1"), _thought("g1"))

    _, held = _replayed(log, stored, None)

    assert _ids(held) == ["u0", "a0", "k0-later", "a1", "k0-r", "c1", "g1"]


def test_a_call_naming_no_parent_does_not_land_in_a_stored_message_without_an_id() -> None:
    stored = [{"role": "assistant", "content": "a"}, _user("x")]

    _, held = _replayed(_run(_call("k1"), _answer("k1-r", "k1")), stored, None)

    assert held[:2] == stored
    assert _ids(held[2:]) == ["k1", "k1-r"]


# From here on, whatever wrote the log.


@pytest.mark.parametrize("kept", [True, False], ids=["thread kept", "older log"])
@pytest.mark.parametrize("missing", ["content", "activityType", "messageId", None])
def test_a_drawing_the_client_cannot_use_leaves_the_messages_as_they_were(
    kept: bool, missing: str | None
) -> None:
    held = [_drawing("c1")]
    drawing = {k: v for k, v in _draw("c1", {"n": 2}).items() if k != missing}
    log = _run(drawing if missing else drawing | {"messageId": ["c1"]})

    assert _replayed(log, held, held if kept else None) == (held, held)


@pytest.mark.parametrize("kind", ["TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"])
def test_an_event_for_a_message_nobody_began_does_not_fail_the_replay(kind: str) -> None:
    ghost = {"type": kind, "messageId": "ghost", "delta": "x"}

    assert _ids(_replayed(_run(_text("m1"), ghost), [], [])[1]) == ["m1"]


def test_a_first_thought_opens_behind_the_blanks_of_what_the_run_made_before_it() -> None:
    events = [_text("m1"), _call("k1", parentMessageId="m1"), _answer("k1-r", "k1"), _call("k2")]
    events += [_answer("k2-r", "k2"), _draw("c1"), _thought("g1"), _text("m2"), _thought("g2")]

    opening, held = _replayed(_run(*events), [], [_user()])

    unfilled = {"id": "k2", "type": "function", "function": {"name": "ask", "arguments": ""}}
    assert opening == [
        _user(),
        {"id": "m1", "role": "assistant", "content": ""},
        {"id": "k2", "role": "assistant", "toolCalls": [unfilled]},
        {"id": "c1", "role": "assistant", "content": ""},
        _reasoning("g1"),
    ]
    assert _ids(held) == ["u1", "m1", "k1-r", "k2", "k2-r", "c1", "g1", "m2", "g2"]


def test_a_run_that_never_reasons_opens_with_no_blanks() -> None:
    assert _replayed(_run(_text("m1"), _call("k1")), [], [_user()])[0] == [_user()]


def test_a_thread_that_holds_a_thought_opens_with_no_blanks() -> None:
    thread = [_reasoning("g0", "before"), _user()]

    assert _replayed(_run(_text("m1"), _thought("g1")), [], thread)[0] == thread


def test_a_drawing_that_replaces_nothing_opens_whole_before_the_thought_it_precedes() -> None:
    log = _run(_draw("c1", replace=False), _thought("g1"))

    assert _replayed(log, [], [_user()])[0] == [_user(), _drawing("c1"), _reasoning("g1")]


_S2 = {"subagentRunId": "s2"}


@pytest.mark.parametrize(
    ("events", "opens"),
    [
        ([_text("m1"), _call("k1", parentMessageId="m1", **_S), _thought("g1")], []),
        ([_text("m1", **_S), _text("m1", **_S2), _thought("g1")], []),
        ([_text("m1"), _thought("g1"), _thought("g1") | _S], []),
        ([_text("m1", **_S), _call("k1", parentMessageId="m1", **_S), _thought("g1")], ["m1"]),
        ([_text("m1", **_S), _more("m1"), _thought("g1")], ["m1"]),
        ([_text("m1"), _thought("g1"), _text("m2", **_S)], ["m1"]),
        ([_text("m1"), _call("k1", parentMessageId="a0", **_S), _thought("g1")], ["m1"]),
        ([_text("m1"), _thought("g1"), _call("k1", parentMessageId="g1", **_S)], ["m1"]),
    ],
    ids=[
        "its call",
        "its text",
        "its thought",
        "the same agent's",
        "nobody's",
        "a later message",
        "a held one",
        "a call sent with no parent",
    ],
)
def test_no_blank_opens_that_the_client_would_refuse_another_agents_event_for(
    events: list[dict[str, Any]], opens: list[str]
) -> None:
    opening, _ = _replayed(_run(*events), [], [_said("a0")])

    assert _ids(opening) == ["a0", *([*opens, "g1"] if opens else [])]


def test_only_a_call_is_sent_without_a_parent_the_client_would_refuse() -> None:
    begun = SUBAGENT_RUN[2] | {"parentMessageId": "u1"}
    _, fold = replay_head(_run(), [_user()])

    assert fold.sent(begun) == begun
    assert fold.sent(_call("k1", parentMessageId="u1")) == _call("k1")


def test_no_blank_answer_opens_that_the_client_would_move_to_its_call() -> None:
    log = _run(_answer("r0", "k9"), _call("k9"), _thought("g1"))

    assert _replayed(log, [], [_user()])[0] == [_user()]


def test_an_answer_the_thread_holds_ahead_of_its_call_stays_there() -> None:
    thread = [_result("r0", "k1"), _asking("a1", "k1")]

    opening, _ = _replayed(_run(_text("m1"), _thought("g1")), [], thread)

    assert _ids(opening) == ["r0", "a1", "m1", "g1"]


def test_a_message_its_first_call_made_opens_with_no_call() -> None:
    opening, _ = _replayed(_run(_call("k1", parentMessageId="m9"), _thought("g1")), [], [])

    assert opening[0] == {"id": "m9", "role": "assistant", "toolCalls": []}


@pytest.mark.parametrize(
    ("thread", "events", "opens"),
    [
        ([_asking("a0", "k2"), _said("m2")], [_draw("m2"), _answer("m2", "k2")], ["a0"]),
        ([_said("m2"), _asking("a0", "k2")], [_draw("m2"), _answer("m2", "k2")], ["m2", "a0"]),
        ([_asking("a0", "k2"), _said("m2")], [_text("m2"), _answer("m2", "k2")], ["a0", "m2"]),
        ([_asking("a0", "k2"), _drawing("m2")], [_draw("m2"), _answer("m2", "k2")], ["a0", "m2"]),
        ([_said("m2")], [_draw("m2")], ["m2"]),
    ],
    ids=["drawn over", "in another place", "not drawn over", "a drawing before", "not reused"],
)
def test_a_message_drawn_over_whose_id_the_run_reuses_is_left_to_its_drawing(
    thread: list[dict[str, Any]], events: list[dict[str, Any]], opens: list[str]
) -> None:
    assert _ids(_replayed(_run(*events), [], thread)[0]) == opens


def test_a_drawing_that_replaces_nothing_leaves_the_message_it_names() -> None:
    assert _replayed(_run(_draw("a0", replace=False)), [], [_said("a0")])[1] == [_said("a0")]


def test_another_answer_to_an_answered_call_lands_by_the_last_message_that_asked() -> None:
    thread = [_asking("a0", "k0"), _result("r0", "k0"), _asking("a1", "k0"), _result("r1", "k0")]

    _, held = _replayed(_run(_answer("r2", "k0")), [], [*thread, _user()])

    assert _ids(held) == ["a0", "r0", "a1", "r1", "r2", "u1"]


def test_a_blank_keeps_the_call_of_its_own_id_as_first_made() -> None:
    again = _call("a1", parentMessageId="a1") | {"toolCallName": "tell"}

    opening, _ = _replayed(
        _run(_call("a1"), again, _draw("a1", replace=False), _thought("g1")), [], []
    )

    [call] = opening[0]["toolCalls"]
    assert call["function"] == {"name": "ask", "arguments": ""}


def test_a_blank_carries_nothing_a_later_start_of_its_message_brings() -> None:
    log = _run(_text("m1"), _text("m1", metadata={"k": 1}, name="late"), _thought("g1"))

    assert _replayed(log, [], [])[0][0] == {"id": "m1", "role": "assistant", "content": ""}


def test_an_answer_no_call_holds_opens_ahead_of_the_thought_after_it() -> None:
    thread = [_asking("a1", "k0"), _drawing("c0"), _user()]
    log = _run(_answer("r0", "k0"), _answer("r1", "lost"), _call("k1"), _thought("g1"))

    opening, held = _replayed(log, [], thread)

    assert _ids(opening) == ["a1", "c0", "r0", "u1", "r1", "k1", "g1"]
    assert _ids(held) == ["a1", "c0", "r0", "u1", "r1", "k1", "g1"]


def test_an_id_the_run_leaves_on_two_messages_replays_as_the_client_saw_it() -> None:
    thread = [_asking("a0", "k2"), _asking("a1", "k2")]
    answers = [_answer("x2", "k2"), _answer("r1", "k3"), _answer("m2", "k2")]
    log = _run(_draw("m2"), *answers, _thought("g1"))
    live = _Client(deepcopy(thread))
    for entry in log:
        live.add(entry.event)

    _, held = _replayed(log, [], thread)

    assert sorted(_ids(held)) == ["a0", "a1", "g1", "m2", "m2", "r1", "x2"]
    assert held == live.messages


def _expired(*_: object) -> None:
    raise TimeoutError


@pytest.mark.parametrize("kept", [True, False], ids=["thread kept", "older log"])
def test_results_and_calls_started_over_drawings_open_a_replay_that_settles(kept: bool) -> None:
    call = _asking("a1", "k0", content="earlier")
    held = _user("u0")
    log = _run(
        _answer("k0-r", "k0"),
        _draw("a1"),
        _call("k0"),
        _draw("k0"),
        _call("k0", parentMessageId="a1"),
        _draw("a1", replace=False),
        _thought("g1"),
        echoed=[held, call],
    )

    previous = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(10)  # An opening that never settles fails here rather than hanging the run.
    try:
        heads = [
            replay_head(
                log[:end], [held, call] if kept else messages_before_run(log[:end], [call])
            )[0]
            for end in range(1, len(log) + 1)
        ]
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)

    assert {head[0]["type"] for head in heads} == {"RUN_STARTED"}


def _to_no_call(i: int) -> list[dict[str, Any]]:
    return [_answer(f"r{i}", f"z{i}"), _call(f"q{i}"), _answer(f"s{i}", f"q{i}")]


def _to_a_call_drawn_over(i: int) -> list[dict[str, Any]]:
    return [_call(f"q{i}", parentMessageId=f"m{i}"), _draw(f"m{i}"), _answer(f"s{i}", f"q{i}")]


@pytest.mark.parametrize("kept", [True, False], ids=["thread kept", "older log"])
@pytest.mark.parametrize("answer", [_to_no_call, _to_a_call_drawn_over])
def test_answers_no_call_holds_are_settled_without_a_fold_for_each(
    answer: Any, kept: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    folds: list[ClientFold] = []
    begin = ClientFold.__init__

    def counted(self: ClientFold, *args: Any, **kwargs: Any) -> None:
        folds.append(self)
        begin(self, *args, **kwargs)

    monkeypatch.setattr(ClientFold, "__init__", counted)
    counts = []
    for answers in (3, 12):
        folds.clear()
        events = [event for i in range(answers) for event in answer(i)]
        log = _run(*events, _thought("g1"))
        replay_head(log, [] if kept else messages_before_run(log, []))
        counts.append(len(folds))

    assert counts[0] == counts[1]
