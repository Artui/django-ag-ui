from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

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


_FIND_SO_FAR = {"name": "find", "arguments": '{"q":'}


def log_of(events: list[dict[str, Any]]) -> list[RunLogEntry]:
    now = datetime.now(UTC)
    return [RunLogEntry(seq=i, event=e, created_at=now) for i, e in enumerate(events, 1)]


def _types(head: list[dict[str, Any]]) -> list[str]:
    return [e["type"] for e in head]


def test_an_empty_log_has_no_head() -> None:
    assert replay_head([], [], after=0) == ([], 0)


def test_mid_subagent_the_head_reopens_its_subagent_step_and_message_with_their_tags() -> None:
    head, cut = replay_head(log_of(SUBAGENT_RUN), [], after=14)

    assert cut == 14
    assert _types(head) == [
        "RUN_STARTED",
        "MESSAGES_SNAPSHOT",
        "STEP_STARTED",
        "SUBAGENT_STARTED",
        "STEP_STARTED",
        "TEXT_MESSAGE_START",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
    ]
    assert head[-1] == {"type": "TOOL_CALL_ARGS", "toolCallId": "c1", "delta": '{"q":', **_S}
    assert head[1]["messages"] == [
        {"id": "rs", "role": "reasoning", "content": "hmm", **_S},
        {"id": "m1", "role": "assistant", "content": "Looking", **_S},
        {
            "id": "c1",
            "role": "assistant",
            "toolCalls": [
                {"id": "c1", "type": "function", "function": {"name": "find", "arguments": '{"q":'}}
            ],
            **_S,
        },
    ]


def test_closed_entities_are_not_reopened_and_a_tool_call_finds_its_parent() -> None:
    head, cut = replay_head(log_of(SUBAGENT_RUN), [], after=28)

    assert cut == 28
    assert _types(head) == ["RUN_STARTED", "MESSAGES_SNAPSHOT", "STEP_STARTED"]
    ids = [(m["id"], [c["id"] for c in m.get("toolCalls", ())]) for m in head[1]["messages"]]
    assert ids == [
        ("rs", []),
        ("m1", []),
        ("c1", ["c1"]),
        ("tr1", []),
        ("a2", ["c2"]),
        ("tr2", []),
        ("c3", ["c3"]),
    ]


def test_a_terminal_event_is_left_to_the_tail_even_past_it() -> None:
    head, cut = replay_head(log_of(SUBAGENT_RUN), [], after=500)

    assert cut == len(SUBAGENT_RUN) - 1
    assert "RUN_FINISHED" not in _types(head)


def test_after_zero_opens_with_the_stored_transcript_less_what_the_run_streams() -> None:
    stored = [{"id": "u1", "role": "user", "content": "hi"}, {"id": "m1", "role": "assistant"}]

    head, cut = replay_head(log_of(SUBAGENT_RUN), stored, after=0)

    assert cut == 1
    assert head[1] == {"type": "MESSAGES_SNAPSHOT", "messages": [stored[0]]}


def test_a_run_started_echoing_its_input_adds_the_messages_the_store_lacks() -> None:
    echo = [
        {"id": "u1", "role": "user", "content": "hi"},
        {"id": "u2", "role": "user", "content": "go"},
    ]
    started = {**SUBAGENT_RUN[0], "input": {"messages": echo}}

    head, _ = replay_head(log_of([started, *SUBAGENT_RUN[1:]]), [echo[0]], after=1)

    assert head[0] is started
    assert head[1]["messages"] == echo


def test_a_tool_call_with_no_arguments_yet_is_reopened_without_an_args_event() -> None:
    head, _ = replay_head(log_of(SUBAGENT_RUN), [], after=13)

    assert head[-1] == SUBAGENT_RUN[12]


def test_a_tool_call_hung_on_an_assistant_message_joins_it() -> None:
    events = [
        SUBAGENT_RUN[0],
        {"type": "TEXT_MESSAGE_START", "messageId": "m1", "role": "assistant"},
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "c1",
            "toolCallName": "f",
            "parentMessageId": "m1",
        },
    ]

    head, _ = replay_head(log_of(events), [], after=3)

    assert head[1]["messages"] == [
        {
            "id": "m1",
            "role": "assistant",
            "content": "",
            "toolCalls": [
                {"id": "c1", "type": "function", "function": {"name": "f", "arguments": ""}}
            ],
        }
    ]


_ANSWERED = {"model_id": "openai:gpt-5", "model_fallback": True}


def _messages_after(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *events]), [], after=len(events) + 1)
    return head[1]["messages"]


def test_a_replayed_message_carries_the_metadata_its_events_streamed() -> None:
    messages = _messages_after(
        [
            {"type": "TEXT_MESSAGE_START", "messageId": "m1", "role": "assistant"},
            {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "hi"},
            {"type": "TEXT_MESSAGE_END", "messageId": "m1", "metadata": _ANSWERED},
            {"type": "TEXT_MESSAGE_START", "messageId": "m2", "role": "assistant"},
            {"type": "TEXT_MESSAGE_END", "messageId": "m2"},
            {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "f"},
            {"type": "TOOL_CALL_END", "toolCallId": "c1"},
            {
                "type": "TOOL_CALL_RESULT",
                "messageId": "tr1",
                "toolCallId": "c1",
                "content": "x",
                "metadata": {"outcome": "denied"},
            },
        ]
    )

    assert [(m["id"], m.get("metadata")) for m in messages] == [
        ("m1", _ANSWERED),
        ("m2", None),
        ("c1", None),
        ("tr1", {"outcome": "denied"}),
    ]
    assert "metadata" not in messages[1]


def test_later_metadata_on_a_message_overrides_key_by_key_as_the_client_merges_it() -> None:
    first = {"model_id": "a", "kept": 1}
    messages = _messages_after(
        [
            {"type": "TEXT_MESSAGE_START", "messageId": "m1", "role": "assistant"},
            {"type": "TEXT_MESSAGE_END", "messageId": "m1", "metadata": first},
            {"type": "TEXT_MESSAGE_END", "messageId": "m1", "metadata": {"model_id": "b"}},
        ]
    )

    assert messages[0]["metadata"] == {"model_id": "b", "kept": 1}


def test_a_replayed_tool_call_carries_the_connector_its_start_was_stamped_with() -> None:
    stamp = {"connector": {"id": "7", "name": "Linear"}}
    start = {"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "f", "metadata": stamp}

    (message,) = _messages_after([start, {"type": "TOOL_CALL_END", "toolCallId": "c1"}])

    assert message["toolCalls"][0]["metadata"] == stamp
    assert "metadata" not in message


def _replayed(
    events: list[dict[str, Any]], stored: list[dict[str, Any]] | None = None, after: int = 99
) -> list[dict[str, Any]]:
    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *events]), stored or [], after=after)
    return head[1]["messages"]


def _drawn(message_id: str, content: Any = None, **more: Any) -> dict[str, Any]:
    event = {"type": "ACTIVITY_SNAPSHOT", "messageId": message_id, "activityType": "chart"}
    return event | {"content": {"v": 1} if content is None else content} | more


def _patched(message_id: str, *patch: dict[str, Any], **more: Any) -> dict[str, Any]:
    event = {"type": "ACTIVITY_DELTA", "messageId": message_id, "activityType": "chart"}
    return event | {"patch": list(patch)} | more


def _said(message_id: str) -> list[dict[str, Any]]:
    return [
        {"type": "TEXT_MESSAGE_START", "messageId": message_id, "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": message_id, "delta": "hi"},
        {"type": "TEXT_MESSAGE_END", "messageId": message_id},
    ]


def _activity(message_id: str, **more: Any) -> dict[str, Any]:
    base = {"id": message_id, "role": "activity", "activityType": "chart", "content": {"v": 1}}
    return base | more


@pytest.mark.parametrize("replace", [{}, {"replace": None}, {"replace": True}])
def test_an_activity_snapshot_joins_the_messages_where_it_was_drawn(
    replace: dict[str, Any],
) -> None:
    messages = _replayed([*_said("m1"), _drawn("c1", **replace), *_said("m2")])

    assert [m["id"] for m in messages] == ["m1", "c1", "m2"]
    assert messages[1] == _activity("c1")


def test_a_snapshot_carries_the_subagent_and_metadata_it_was_drawn_with() -> None:
    drawn = _drawn("c1", subagentRunId="s1", metadata={"k": 1})

    (message,) = _replayed([drawn])

    assert message == _activity("c1", subagentRunId="s1", metadata={"k": 1})


def test_a_second_snapshot_replaces_in_place_and_takes_the_new_attribution() -> None:
    first = _drawn("c1", subagentRunId="s1", metadata={"a": 1})
    again = _drawn("c1", {"v": 2}, activityType="chart2", metadata={"b": 2})

    messages = _replayed([first, *_said("m1"), again])

    assert messages == [
        _activity("c1", activityType="chart2", content={"v": 2}, metadata={"a": 1, "b": 2}),
        *messages[1:],
    ]
    assert [m["id"] for m in messages] == ["c1", "m1"]


def test_a_second_snapshot_may_move_an_activity_to_a_subagent() -> None:
    messages = _replayed([_drawn("c1"), _drawn("c1", {"v": 2}, subagentRunId="s2")])

    assert messages == [_activity("c1", content={"v": 2}, subagentRunId="s2")]


def test_a_snapshot_that_replaces_nothing_changes_only_the_metadata() -> None:
    first = _drawn("c1", subagentRunId="s1", metadata={"a": 1})
    kept = _drawn("c1", {"v": 2}, activityType="chart2", replace=False, metadata={"b": 2})

    messages = _replayed([first, kept])

    assert messages == [_activity("c1", subagentRunId="s1", metadata={"a": 1, "b": 2})]


def test_a_snapshot_over_a_message_that_is_no_activity_replaces_it_or_leaves_it() -> None:
    spoken = [*_said("m1"), *_said("m2")]

    replaced = _replayed([*spoken, _drawn("m1", metadata={"k": 1})])
    left = _replayed([*spoken, _drawn("m1", replace=False, metadata={"k": 1})])

    assert replaced == [
        _activity("m1", metadata={"k": 1}),
        {"id": "m2", "role": "assistant", "content": "hi"},
    ]
    assert [m["role"] for m in left] == ["assistant", "assistant"]
    assert "metadata" not in left[0]


def test_an_activity_drawn_over_an_open_message_ignores_the_rest_of_it() -> None:
    start, *rest = _said("m1")
    call = {"type": "TOOL_CALL_START", "toolCallId": "t1", "toolCallName": "look"}
    args = {"type": "TOOL_CALL_ARGS", "toolCallId": "t1", "delta": "{}"}
    start_call = call | {"parentMessageId": "m2"}

    said = _replayed([start, _drawn("m1"), *[e | {"metadata": {"k": 1}} for e in rest]])
    called = _replayed([*_said("m2"), start_call, _drawn("m2"), args])

    assert said == [_activity("m1")]
    assert called == [_activity("m2")]


def test_a_delta_patches_the_content_and_names_the_activity_type_it_carries() -> None:
    op = {"op": "replace", "path": "/v", "value": 5}

    messages = _replayed(
        [_drawn("c1"), _patched("c1", op, activityType="chart2", metadata={"k": 1})]
    )

    assert messages == [_activity("c1", content={"v": 5}, activityType="chart2", metadata={"k": 1})]


def test_a_delta_with_no_patch_or_no_content_to_patch_starts_from_what_the_client_does() -> None:
    patch = {"op": "add", "path": "/v", "value": 5}
    bare = {"type": "ACTIVITY_DELTA", "messageId": "c1", "activityType": "chart"}

    empty = _replayed([_drawn("c1", content={}), _patched("c1", patch)])
    unpatched = _replayed([_drawn("c1"), bare | {"patch": None}])
    fresh = _replayed([_drawn("c1", content=None, replace=True), bare])

    assert empty[0]["content"] == {"v": 5}
    assert unpatched[0]["content"] == {"v": 1}
    assert fresh[0]["content"] == {"v": 1}


def test_a_delta_for_a_message_the_client_does_not_hold_or_that_is_no_activity_is_dropped() -> None:
    op = {"op": "add", "path": "/x", "value": 5}

    messages = _replayed(
        [*_said("m1"), _patched("nowhere", op), _patched("m1", op, metadata={"k": 1})]
    )

    assert messages == [{"id": "m1", "role": "assistant", "content": "hi"}]


def test_a_patch_that_fails_leaves_the_content_but_not_the_metadata() -> None:
    bad = {"op": "remove", "path": "/missing"}

    messages = _replayed(
        [_drawn("c1"), _patched("c1", bad, activityType="chart2", metadata={"k": 1})]
    )

    assert messages == [_activity("c1", metadata={"k": 1})]


def test_a_run_that_updates_a_stored_message_updates_it_where_it_sits() -> None:
    stored = [_activity("c1"), {"id": "m1", "role": "assistant", "content": "x"}, _activity("c2")]
    events = [
        _drawn("c1", {"v": 2}, metadata={"k": 1}),
        _patched("c1", {"op": "add", "path": "/w", "value": 3}),
        _drawn("m1", {"v": 4}),
        *_said("m2"),
    ]

    messages = _replayed(events, stored)

    assert [m["id"] for m in messages] == ["c1", "m1", "c2", "m2"]
    assert messages[0] == _activity("c1", content={"v": 2, "w": 3}, metadata={"k": 1})
    assert messages[1] == _activity("m1", content={"v": 4})
    assert messages[2] is stored[2]
    assert stored[0] == _activity("c1")


def test_a_stored_message_the_run_changes_only_later_stays_as_stored_until_then() -> None:
    stored = [_activity("c1")]
    events = [*_said("m1"), _drawn("c1", {"v": 2})]

    before, _ = replay_head(log_of([SUBAGENT_RUN[0], *events]), stored, after=4)
    after, _ = replay_head(log_of([SUBAGENT_RUN[0], *events]), stored, after=5)

    assert [m["id"] for m in before[1]["messages"]] == ["c1", "m1"]
    assert before[1]["messages"][0] is stored[0]
    assert after[1]["messages"][0]["content"] == {"v": 2}


def test_a_message_the_run_echoes_is_updated_like_a_stored_one() -> None:
    echoed = [_activity("c1")]
    started = {**SUBAGENT_RUN[0], "input": {"messages": echoed}}

    head, _ = replay_head(log_of([started, _drawn("c1", {"v": 2})]), [], after=99)

    assert head[1]["messages"] == [_activity("c1", content={"v": 2})]


def test_a_snapshot_that_replaces_nothing_still_draws_an_activity_the_client_lacks() -> None:
    assert _replayed([_drawn("c1", replace=False)]) == [_activity("c1")]


def test_a_delta_on_a_stored_activity_with_no_content_patches_an_empty_one() -> None:
    stored = [{"id": "c1", "role": "activity", "activityType": "chart"}]
    op = {"op": "add", "path": "/v", "value": 5}

    (message,) = _replayed([_patched("c1", op)], stored)

    assert message == _activity("c1", content={"v": 5})


def test_a_message_both_stored_and_echoed_is_updated_from_the_stored_one() -> None:
    stored = [_activity("c1", content={"v": "stored"})]
    started = {**SUBAGENT_RUN[0], "input": {"messages": [_activity("c1", content={"v": "echo"})]}}
    op = {"op": "add", "path": "/w", "value": 5}

    head, _ = replay_head(log_of([started, _patched("c1", op)]), stored, after=99)

    assert head[1]["messages"] == [_activity("c1", content={"v": "stored", "w": 5})]
