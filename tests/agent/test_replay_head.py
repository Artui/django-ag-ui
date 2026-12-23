from __future__ import annotations

import json
import signal
import sys
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from ag_ui.core import ActivityDeltaEvent, ActivitySnapshotEvent
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.apply_json_patch import apply_json_patch
from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.replay_head import replay_head
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_events_view import _body, _drain, _events, _factory, _route, _settled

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


_RS_BLANK = {"id": "rs", "role": "reasoning", "content": "", **_S}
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


def test_after_zero_opens_with_the_stored_transcript_and_the_runs_first_thought_blank() -> None:
    stored = [{"id": "u1", "role": "user", "content": "hi"}, {"id": "m1", "role": "assistant"}]

    head, cut = replay_head(log_of(SUBAGENT_RUN), stored, after=0)

    assert cut == 1
    assert head[1] == {"type": "MESSAGES_SNAPSHOT", "messages": [stored[0], _RS_BLANK]}


def test_a_run_started_echoing_its_input_adds_the_messages_the_store_lacks() -> None:
    echo = [
        {"id": "u1", "role": "user", "content": "hi"},
        {"id": "u2", "role": "user", "content": "go"},
    ]
    started = {**SUBAGENT_RUN[0], "input": {"messages": echo}}

    head, _ = replay_head(log_of([started, *SUBAGENT_RUN[1:]]), [echo[0]], after=1)

    assert head[0] == SUBAGENT_RUN[0]
    assert "input" in started
    assert head[1]["messages"] == [*echo, _RS_BLANK]


def _encrypted(subtype: str, entity_id: str, value: str = "sealed") -> dict[str, Any]:
    event = {"type": "REASONING_ENCRYPTED_VALUE", "subtype": subtype}
    return event | {"entityId": entity_id, "encryptedValue": value}


def test_an_encrypted_value_is_kept_on_the_message_or_the_call_it_names() -> None:
    call = {"type": "TOOL_CALL_START", "toolCallId": "k1", "toolCallName": "find"}
    events = [*_said("m1"), call | {"parentMessageId": "m1"}]
    events += [_encrypted("tool-call", "k1", "for the call"), _encrypted("message", "m1")]

    (message,) = _replayed(events)

    assert message["encryptedValue"] == "sealed"
    assert [c["encryptedValue"] for c in message["toolCalls"]] == ["for the call"]


@pytest.mark.parametrize("subtype", ["message", "tool-call"])
def test_an_encrypted_value_for_an_activity_or_for_nothing_is_ignored(subtype: str) -> None:
    drawn = _drawn("c1")

    messages = _replayed([drawn, _encrypted(subtype, "c1"), _encrypted(subtype, "nowhere")])

    assert messages == _replayed([drawn])


def test_an_encrypted_value_past_the_cut_is_not_in_the_head() -> None:
    log = log_of([SUBAGENT_RUN[0], *_said("m1"), _encrypted("message", "m1")])

    head, _ = replay_head(log, [], after=len(log) - 1)

    assert "encryptedValue" not in head[1]["messages"][0]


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


def test_an_activity_drawn_over_an_open_call_is_redrawn_past_it() -> None:
    start, *rest = _said("m1")
    call = {"type": "TOOL_CALL_START", "toolCallId": "t1", "toolCallName": "look"}
    args = {"type": "TOOL_CALL_ARGS", "toolCallId": "t1", "delta": "{}"}
    start_call = call | {"parentMessageId": "m2"}

    said = _replayed([start, _drawn("m1"), *[e | {"metadata": {"k": 1}} for e in rest]])
    events = [SUBAGENT_RUN[0], *_said("m2"), start_call, _drawn("m2"), args]
    head, _ = replay_head(log_of(events), [], after=99)

    assert said == [_activity("m1")]
    assert head[1]["messages"] == [{"id": "m2", "role": "assistant", "content": ""}]
    assert head[2:] == [start_call, _drawn("m2")]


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


def _nest(depth: int) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for _ in range(depth):
        value = {"a": value}
    return value


def _without(event: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in event.items() if k != key}


_OP = {"op": "add", "path": "/w", "value": 3}


@pytest.mark.parametrize(
    "event",
    [
        _without(_drawn("c1"), "content"),
        _without(_drawn("c1"), "activityType"),
        _without(_drawn("c1"), "messageId"),
        _without(_patched("c1", _OP), "messageId"),
        _drawn(["c1"]),
        _patched(["c1"], _OP),
        _drawn("c1", metadata=[1]),
        _patched("c1", _OP, metadata=[1]),
        _drawn("c1", metadata="x"),
    ],
)
def test_an_activity_event_the_client_cannot_use_leaves_the_messages_as_they_were(
    event: dict[str, Any],
) -> None:
    stored = [_activity("c1", metadata={"k": 1})]

    head, _ = replay_head(log_of([SUBAGENT_RUN[0], event]), stored, after=99)

    assert head[1]["messages"] == stored
    assert head[1]["messages"][0] is stored[0]


def test_a_coming_drawing_with_no_type_over_no_assistant_message_is_let_be() -> None:
    stored = [_activity("c1")]
    log = log_of([SUBAGENT_RUN[0], _without(_drawn("c1"), "activityType")])

    head, _ = replay_head(log, stored, after=0)

    assert head[1]["messages"] == stored


def test_a_delta_with_no_activity_type_changes_the_metadata_but_not_the_content() -> None:
    stored = [_activity("c1")]

    (message,) = _replayed(
        [_without(_patched("c1", _OP, metadata={"k": 1}), "activityType")], stored
    )

    assert message == _activity("c1", metadata={"k": 1})


_NEST_LIMIT = 20


def _levels(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + max(map(_levels, value.values()), default=0)
    if isinstance(value, list):
        return 1 + max(map(_levels, value), default=0)
    return 0


def _copy_of_bounded_depth(value: Any) -> Any:
    if _levels(value) > _NEST_LIMIT:
        raise RecursionError
    return deepcopy(value)


@pytest.fixture
def bounded_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """A patch's copy that gives up at ``_NEST_LIMIT``, whatever Python's recursion limit is."""
    copier = SimpleNamespace(deepcopy=_copy_of_bounded_depth)
    monkeypatch.setattr(sys.modules[apply_json_patch.__module__], "copy", copier)


@pytest.mark.usefixtures("bounded_copy")
def test_a_patch_that_cannot_be_applied_to_content_too_deep_to_copy_keeps_the_content() -> None:
    stored = [_activity("c1", content=_nest(_NEST_LIMIT + 1))]

    (message,) = _replayed([_patched("c1", _OP, metadata={"k": 1})], stored)

    assert message["content"] is stored[0]["content"]
    assert message["metadata"] == {"k": 1}


@pytest.mark.parametrize("stored_metadata", [None, {}])
def test_metadata_on_an_activity_stored_with_none_is_merged_into_an_empty_one(
    stored_metadata: Any,
) -> None:
    stored = [_activity("c1", metadata=stored_metadata)]

    (message,) = _replayed([_patched("c1", _OP, metadata={"k": 1})], stored)

    assert message["metadata"] == {"k": 1}


def test_a_snapshot_nested_deeper_than_a_copy_can_follow_still_replays() -> None:
    (message,) = _replayed([_drawn("c1", _nest(550))])

    assert message["id"] == "c1"


def _json_of_bounded_depth(value: Any) -> str:
    if _levels(value) > _NEST_LIMIT:
        raise RecursionError
    return json.dumps(value)


def test_an_activity_the_head_would_nest_too_deep_to_encode_is_left_out_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encoder = SimpleNamespace(dumps=_json_of_bounded_depth)
    monkeypatch.setattr(sys.modules[ClientFold.__module__], "json", encoder)
    content = _nest(_NEST_LIMIT - 2)
    assert _json_of_bounded_depth({"content": content})
    log = log_of([SUBAGENT_RUN[0], _drawn("c1", content)])

    raised, head = False, []
    try:
        head, _ = replay_head(log, [], after=99)
    except RecursionError:
        raised = True

    assert not raised
    assert json.dumps(head)
    assert head[1]["messages"] == []


@pytest.mark.parametrize(
    "ghost",
    [
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "ghost", "delta": "x"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": "ghost", "delta": "x"},
        {"type": "TEXT_MESSAGE_END", "messageId": "ghost"},
    ],
)
def test_a_malformed_event_past_the_cut_does_not_fail_the_head(ghost: dict[str, Any]) -> None:
    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *_said("m1"), ghost]), [], after=2)

    assert [m["id"] for m in head[1]["messages"]] == ["m1"]


def _own_run(*events: dict[str, Any], echoed: list[dict[str, Any]]) -> list[RunLogEntry]:
    return log_of([{**SUBAGENT_RUN[0], "input": {"messages": echoed}}, *events])


_PROMPT = {"id": "u1", "role": "user", "content": "hi"}
_EARLIER = [{"id": "u0", "role": "user", "content": "before"}, _activity("e1", content={"v": 0})]
_OWN = [{"id": "m1", "role": "assistant", "content": "hi"}, _activity("c1")]


@pytest.mark.parametrize(
    "echoed",
    [[_PROMPT], [], [*_EARLIER, _PROMPT]],
    ids=["new turn", "nothing", "whole thread"],
)
def test_a_finished_runs_own_activity_replays_where_the_run_drew_it(
    echoed: list[dict[str, Any]],
) -> None:
    stored = [*_EARLIER, _PROMPT, *_OWN]
    events = [*_said("m1"), _drawn("c1"), _drawn("e1", {"v": 9})]

    head, _ = replay_head(_own_run(*events, echoed=echoed), stored, after=99)

    messages = head[1]["messages"]
    assert [m["id"] for m in messages] == ["u0", "e1", "u1", "m1", "c1"]
    assert messages[1]["content"] == {"v": 9}
    assert messages[3:] == _OWN


_STARTS = {
    "text": (_said("m1"), {"id": "m1", "role": "assistant", "content": "hi"}),
    "reasoning": (
        [
            {"type": "REASONING_MESSAGE_START", "messageId": "m1", "role": "reasoning"},
            {"type": "REASONING_MESSAGE_CONTENT", "messageId": "m1", "delta": "hi"},
        ],
        {"id": "m1", "role": "reasoning", "content": "hi"},
    ),
    "result": (
        [{"type": "TOOL_CALL_RESULT", "messageId": "m1", "toolCallId": "k1", "content": "hi"}],
        {"id": "m1", "role": "tool", "toolCallId": "k1", "content": "hi"},
    ),
}


@pytest.mark.parametrize("start", _STARTS)
def test_a_run_that_echoed_nothing_is_known_by_the_first_message_it_streamed(start: str) -> None:
    events, written = _STARTS[start]
    stored = [*_EARLIER, written, _activity("c1")]

    head, _ = replay_head(_own_run(*events, _drawn("c1"), echoed=[]), stored, after=99)

    assert [m["id"] for m in head[1]["messages"]] == ["u0", "e1", "m1", "c1"]


@pytest.mark.parametrize("echoed", [[_PROMPT], [*_EARLIER, _PROMPT]], ids=["new turn", "thread"])
def test_a_run_that_only_draws_is_known_by_the_turn_it_echoed(echoed: list[Any]) -> None:
    stored = [*_EARLIER, _PROMPT, _activity("c1", content={"v": 2})]
    log = _own_run(_drawn("c1", {"v": 2}), echoed=echoed)

    before, _ = replay_head(log, stored, after=1)
    after, _ = replay_head(log, stored, after=2)

    assert [m["id"] for m in before[1]["messages"]] == ["u0", "e1", "u1"]
    assert [m["id"] for m in after[1]["messages"]] == ["u0", "e1", "u1", "c1"]


def test_a_stored_message_with_no_id_does_not_mark_where_the_new_turn_begins() -> None:
    stored = [{"role": "user", "content": "q"}, _activity("e1"), {"id": "m1", "role": "assistant"}]
    events = [_drawn("e1", {"v": 9}), *_said("m1")]

    head, _ = replay_head(
        _own_run(*events, echoed=[{"role": "user", "content": "q2"}]), stored, after=2
    )

    messages = head[1]["messages"]
    assert [m.get("id") for m in messages] == [None, "e1"]
    assert messages[1]["content"] == {"v": 9}


def test_a_resumed_runs_own_activity_replays_after_the_tool_result_it_resumed_on() -> None:
    result = {"id": "t1", "role": "tool", "toolCallId": "k1", "content": "ok"}
    stored = [*_EARLIER, result, *_OWN]

    head, _ = replay_head(_own_run(*_said("m1"), _drawn("c1"), echoed=[result]), stored, after=99)

    assert [m["id"] for m in head[1]["messages"]] == ["u0", "e1", "t1", "m1", "c1"]


def test_an_earlier_activity_a_run_updates_stays_where_it_sits_beside_one_the_run_wrote() -> None:
    stored = [*_EARLIER, _PROMPT, _OWN[0]]
    events = [_drawn("e1", {"v": 7}), *_said("m1")]

    head, _ = replay_head(_own_run(*events, echoed=[_PROMPT]), stored, after=2)

    messages = head[1]["messages"]
    assert [m["id"] for m in messages] == ["u0", "e1", "u1"]
    assert messages[1]["content"] == {"v": 7}


def test_a_stored_activity_is_left_untouched_by_the_events_that_update_it() -> None:
    stored = [_activity("c1", metadata={"k": 1}), _activity("c2", metadata={"k": 2})]
    kept = json.loads(json.dumps(stored))
    events = [
        _patched("c1", _OP, metadata={"d": 1}),
        _drawn("c2", {"v": 5}, replace=False, metadata={"s": 1}),
    ]

    _replayed(events, stored)

    assert stored == kept


def test_metadata_drawn_after_the_cut_does_not_reach_back_into_a_stored_activity() -> None:
    stored = [_activity("c1")]
    events = [*_said("m1"), _drawn("c1", {"v": 5}, replace=False, metadata={"late": 1})]

    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *events]), stored, after=1)

    assert head[1]["messages"] == [_activity("c1")]
    assert stored == [_activity("c1")]


_FOLDED = [
    SUBAGENT_RUN[1:-1],
    [_drawn("c1"), *_said("m1"), _drawn("m1", replace=False), _patched("m1", _OP), *_said("c1")],
    [
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "k1",
            "toolCallName": "f",
            "parentMessageId": "a",
        },
        _drawn("a", {"v": 1}),
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "k2",
            "toolCallName": "f",
            "parentMessageId": "a",
        },
        {"type": "TOOL_CALL_RESULT", "messageId": "r1", "toolCallId": "k1", "content": "x"},
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "k3",
            "toolCallName": "f",
            "parentMessageId": "r1",
        },
        {"type": "TEXT_MESSAGE_START", "messageId": "a", "role": "assistant"},
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "k4",
            "toolCallName": "f",
            "parentMessageId": "a",
        },
    ],
    [
        {"type": "REASONING_MESSAGE_START", "messageId": "z", "role": "reasoning"},
        _drawn("z", replace=False),
        _drawn("s1", {"v": 1}, replace=False),
        _drawn("s1", {"v": 2}, subagentRunId="x"),
        _patched("s1", _OP, metadata={"k": 1}),
        _drawn("s2", _nest(550)),
        _patched("s2", _OP),
    ],
]


def test_the_fold_that_only_counts_ids_leaves_content_alone() -> None:
    events = [
        *_said("m1"),
        {"type": "REASONING_MESSAGE_START", "messageId": "z1"},
        {"type": "REASONING_MESSAGE_END", "messageId": "z1", "metadata": {"e": 1}},
        {
            "type": "TOOL_CALL_START",
            "toolCallId": "k1",
            "toolCallName": "f",
            "parentMessageId": "m1",
        },
        {"type": "TOOL_CALL_ARGS", "toolCallId": "k1", "delta": "{}"},
        {"type": "TEXT_MESSAGE_END", "messageId": "m1", "metadata": {"k": 1}},
        _encrypted("message", "m1"),
        _drawn("c1"),
        _patched("c1", _OP),
    ]
    ids_only, full = ClientFold([], ids_only=True), ClientFold([])

    for event in events:
        ids_only.add(event)
        full.add(event)

    assert [m["content"] for m in ids_only.messages] == ["", "", {"v": 1}]
    assert [m["content"] for m in full.messages] == ["hi", "", {"v": 1, "w": 3}]
    assert [m.get("metadata") for m in (ids_only.messages[1], full.messages[1])] == [None, {"e": 1}]
    assert ["encryptedValue" in f.messages[0] for f in (ids_only, full)] == [False, True]
    assert ids_only.messages[0]["toolCalls"][0]["function"]["arguments"] == ""
    assert "metadata" not in ids_only.messages[0]


@pytest.mark.parametrize("events", _FOLDED)
def test_the_ids_a_run_is_followed_by_match_those_of_a_fold_that_keeps_everything(
    events: list[dict[str, Any]],
) -> None:
    known = [_activity("s1"), {"id": "a", "role": "user", "content": "q"}]
    ids_only, full = ClientFold(known, ids_only=True), ClientFold(known)

    for event in events:
        ids_only.add(event)
        full.add(event)
        assert ids_only.made == full.made
        assert [(m["id"], m["role"]) for m in ids_only.messages] == [
            (m["id"], m["role"]) for m in full.messages
        ]


@pytest.mark.django_db(transaction=True)
async def test_a_run_drawing_ever_deeper_content_replays_from_every_seq_through_the_view() -> None:
    tools = FunctionToolset()

    @tools.tool_plain
    def draw() -> ToolReturn:
        """Draw."""
        drawn = ActivitySnapshotEvent(message_id="c1", activity_type="deep", content=_nest(200))
        deltas = [
            ActivityDeltaEvent(
                message_id="c1",
                activity_type="deep",
                patch=[{"op": "add", "path": "/a" * (200 * k) + "/a", "value": _nest(199)}],
            )
            for k in (1, 2, 3)
        ]
        return ToolReturn(return_value="ok", metadata=[drawn, *deltas])

    turns = {"n": 0}

    async def stream_fn(messages: list, info: Any) -> Any:
        turns["n"] += 1
        if turns["n"] == 1:
            yield {0: DeltaToolCall(name="draw", json_args="{}", tool_call_id="k1")}
        else:
            yield "done"

    run_store = DefaultRunStore()
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        toolsets=[tools],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    request = _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    live = _events(await _drain(await _route(server, "endpoint")(request)))
    await _settled(run_store, request)
    deltas = sum(e["type"] == "ACTIVITY_DELTA" for e in live)

    for after in range(len(live) + 1):
        url = f"/agent/threads/t1/events/?after={after}"
        replay = _factory().get(url, headers={"Accept": "text/event-stream"})
        frames = _events(
            await _drain(await _route(server, "thread_events")(replay, thread_id="t1"))
        )
        assert frames[0]["type"] == "RUN_STARTED", after
        assert frames[-1]["type"] == "RUN_FINISHED", after

    assert deltas == 3


def _mused(message_id: str) -> list[dict[str, Any]]:
    return [
        {"type": "REASONING_MESSAGE_START", "messageId": message_id, "role": "reasoning"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": message_id, "delta": "hmm"},
        {"type": "REASONING_MESSAGE_END", "messageId": message_id},
    ]


def _asked(call_id: str, **start: Any) -> list[dict[str, Any]]:
    result = {"messageId": f"{call_id}-result", "toolCallId": call_id, "content": "ok"}
    return [
        {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "ask", **start},
        {"type": "TOOL_CALL_ARGS", "toolCallId": call_id, "delta": "{}"},
        {"type": "TOOL_CALL_END", "toolCallId": call_id},
        {"type": "TOOL_CALL_RESULT", **result},
    ]


_LATE_THOUGHT = [
    *_said("m1"),
    *_asked("k1", parentMessageId="m1"),
    *_asked("k2"),
    _drawn("c1"),
    *_mused("r1"),
    *_said("m2"),
    *_mused("r2"),
]
_THOUGHT_ROW = [_PROMPT, *({"id": i, "role": "reasoning", "content": "hmm"} for i in ("r1", "r2"))]


@pytest.mark.parametrize(
    "stored",
    [[], [_PROMPT], [_PROMPT, {"id": "m1", "role": "assistant", "content": "hi"}], _THOUGHT_ROW],
    ids=["no row yet", "row with the prompt", "row with no thought", "row with the thoughts"],
)
def test_a_thought_the_cut_has_not_reached_has_the_run_stand_in_blank_up_to_it(
    stored: list[dict[str, Any]],
) -> None:
    head, cut = replay_head(_own_run(*_LATE_THOUGHT, echoed=[_PROMPT]), stored, after=0)

    unfilled = {"id": "k2", "type": "function", "function": {"name": "ask", "arguments": ""}}
    assert cut == 1
    assert head[1:] == [
        {
            "type": "MESSAGES_SNAPSHOT",
            "messages": [
                _PROMPT,
                {"id": "m1", "role": "assistant", "content": "", "toolCalls": []},
                {"id": "k2", "role": "assistant", "toolCalls": [unfilled]},
                {"id": "c1", "role": "assistant", "content": ""},
                {"id": "r1", "role": "reasoning", "content": ""},
            ],
        }
    ]


def test_a_result_stands_in_where_its_own_event_would_land_past_a_later_result() -> None:
    calls = [{"id": "k0", "type": "function", "function": {"name": "ask", "arguments": "{}"}}]
    stored = [
        {"id": "a0", "role": "assistant", "content": "earlier", "toolCalls": None},
        {"id": "a1", "role": "assistant", "toolCalls": calls},
    ]
    results = [
        {"type": "TOOL_CALL_RESULT", "messageId": f"{k}-result", "toolCallId": k, "content": "ok"}
        for k in ("k0", "lost")
    ]

    head, _ = replay_head(
        _own_run(*results, *_asked("k1"), *_mused("r1"), echoed=[]), stored, after=0
    )

    ids = ["a0", "a1", "k0-result", "lost-result", "k1", "r1"]
    assert [m["id"] for m in head[1]["messages"]] == ids
    assert head[1]["messages"][3]["content"] == "ok"


def test_a_run_that_never_reasons_has_no_stand_ins() -> None:
    head, _ = replay_head(_own_run(*_said("m1"), *_asked("k1"), echoed=[_PROMPT]), [], after=0)

    assert head[1]["messages"] == [_PROMPT]


def test_an_activity_that_replaces_nothing_stands_in_whole_behind_the_result_before_it() -> None:
    events = [*_asked("k1", parentMessageId="m1"), _drawn("c1", replace=False), *_mused("r1")]

    head, _ = replay_head(_own_run(*events, echoed=[_PROMPT]), _THOUGHT_ROW[:2], after=0)

    assert head[1]["messages"][2:] == [
        {"id": "k1-result", "role": "tool", "toolCallId": "k1", "content": "ok"},
        _activity("c1"),
        {"id": "r1", "role": "reasoning", "content": ""},
    ]


def test_a_message_the_cut_has_reached_is_not_blanked_by_the_stand_ins() -> None:
    log = _own_run(*_LATE_THOUGHT, echoed=[_PROMPT])

    head, cut = replay_head(log, _THOUGHT_ROW, after=3)

    assert cut == 3
    assert [(m["id"], m.get("content")) for m in head[1]["messages"][:2]] == [
        ("u1", "hi"),
        ("m1", "hi"),
    ]
    assert [m["id"] for m in head[1]["messages"]] == ["u1", "m1", "k2", "c1", "r1"]


def test_a_thought_drawn_over_before_the_cut_leaves_the_next_one_to_stand_in() -> None:
    log = _own_run(*_mused("r1"), _drawn("r1"), *_said("m1"), *_mused("r2"), echoed=[_PROMPT])

    head, _ = replay_head(log, [*_THOUGHT_ROW[:1], _THOUGHT_ROW[2]], after=5)

    assert [(m["id"], m["role"]) for m in head[1]["messages"]] == [
        ("u1", "user"),
        ("r1", "activity"),
        ("m1", "assistant"),
        ("r2", "reasoning"),
    ]


@pytest.mark.parametrize(
    ("stored", "after"),
    [
        ([{"id": "r0", "role": "reasoning", "content": "before"}, *_THOUGHT_ROW], 0),
        ([{"id": "r0", "role": "reasoning", "content": "before"}, _PROMPT], 0),
        (_THOUGHT_ROW, 1 + len(_LATE_THOUGHT)),
    ],
    ids=["earlier thought", "only an earlier one", "past it"],
)
def test_a_snapshot_the_client_already_drops_its_thoughts_for_stands_in_only_to_the_drawing(
    stored: list[dict[str, Any]], after: int
) -> None:
    log = _own_run(*_LATE_THOUGHT, echoed=[_PROMPT])
    sent = {e.event.get("messageId") for e in log if e.seq <= after}

    head, _ = replay_head(log, stored, after=after)

    drawing = {"m1", "k1-result", "k2-result", "c1"}
    kept = {"u1", "r0", "k2", *sent, *(drawing if after == 0 else ())}
    assert [m["id"] for m in head[1]["messages"] if m["id"] not in kept] == []
    kept_all = {"@ag-ui/client": {"authoritativeActivityTypes": []}}
    assert head[1].get("metadata") == (kept_all if after == 0 else None)


@pytest.mark.parametrize(
    ("stored", "after", "gone"),
    [
        ([_PROMPT, *_OWN], 0, ["chart"]),
        ([_PROMPT, *_OWN], 5, None),
        ([_PROMPT, _OWN[0]], 0, []),
        ([*_EARLIER, _PROMPT, *_OWN], 0, None),
    ],
    ids=["stored", "already drawn", "not stored", "beside an earlier one"],
)
def test_a_stored_activity_the_run_has_not_drawn_yet_is_declared_gone(
    stored: list[dict[str, Any]], after: int, gone: list[str] | None
) -> None:
    head, _ = replay_head(
        _own_run(*_said("m1"), _drawn("c1"), echoed=[_PROMPT]), stored, after=after
    )

    declared = head[1].get("metadata", {}).get("@ag-ui/client", {})
    assert declared.get("authoritativeActivityTypes") == gone


def _asked_k1(**start: Any) -> list[dict[str, Any]]:
    return [
        {"type": "TOOL_CALL_START", "toolCallId": "k1", "toolCallName": "ask", **start},
        {"type": "TOOL_CALL_ARGS", "toolCallId": "k1", "delta": "{}"},
        {"type": "TOOL_CALL_END", "toolCallId": "k1"},
    ]


def _answer_k1(message_id: str = "k1-result") -> dict[str, Any]:
    result = {"messageId": message_id, "toolCallId": "k1", "content": "ok"}
    return {"type": "TOOL_CALL_RESULT", **result}


def _thought(message_id: str) -> list[dict[str, Any]]:
    return [
        {"type": "REASONING_START", "messageId": message_id},
        {"type": "REASONING_MESSAGE_START", "messageId": message_id, "role": "reasoning"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": message_id, "delta": "hm"},
        {"type": "REASONING_MESSAGE_END", "messageId": message_id},
        {"type": "REASONING_END", "messageId": message_id},
    ]


@pytest.mark.parametrize("after", [5, 6, 7])
def test_a_message_a_drawing_erases_replays_without_the_call_it_asked(after: int) -> None:
    run = [
        SUBAGENT_RUN[0],
        *_said("m1"),
        *_asked_k1(parentMessageId="m1"),
        _drawn("m1"),
        *_said("m2"),
        _answer_k1(),
        *_thought("g1"),
    ]

    head, _ = replay_head(log_of(run), [], after=after)

    messages = head[1]["messages"]
    assert [m["id"] for m in messages] == ["m1", "m2", "k1-result", "g1"]
    assert messages[0]["toolCalls"] == []


def test_a_call_answered_twice_replays_its_second_answer_after_its_first() -> None:
    run = [SUBAGENT_RUN[0], *_asked_k1(), _answer_k1(), *_thought("g1"), _answer_k1("k1-again")]

    head, _ = replay_head(log_of(run), [], after=len(run))

    assert [m["id"] for m in head[1]["messages"]] == ["k1", "k1-result", "k1-again", "g1"]


def test_a_call_answered_twice_in_a_row_leaves_both_answers_to_their_events() -> None:
    answers = [_answer_k1(), _answer_k1("k1-again")]
    run = [SUBAGENT_RUN[0], *_asked_k1(), _drawn("c1"), *answers, *_thought("g1")]

    head, _ = replay_head(log_of(run), [], after=1)

    assert [m["id"] for m in head[1]["messages"]] == ["k1", "c1", "g1"]


@pytest.mark.parametrize(
    "after",
    [2, 8],
)
def test_an_answer_to_a_call_two_stored_messages_hold_goes_to_the_unanswered_one(
    after: int,
) -> None:
    call = {"id": "k0", "type": "function", "function": {"name": "ask", "arguments": "{}"}}
    asked = {"id": "a0", "role": "assistant", "toolCalls": [call]}
    answered = {"id": "k0-result", "role": "tool", "toolCallId": "k0", "content": "ok"}
    stored = [{"id": "u0", "role": "user", "content": "hi"}, asked, {**asked, "id": "a1"}, answered]
    later = {"type": "TOOL_CALL_RESULT", "messageId": "k0-later", "toolCallId": "k0"}
    run = [SUBAGENT_RUN[0], later | {"content": "ok"}, _drawn("c1"), *_thought("g1")]

    head, _ = replay_head(log_of(run), stored, after=after)

    client = ClientFold(head[1]["messages"])
    for event in head[2:]:
        client.add(event)
    ids = [m["id"] for m in client.messages]
    assert ids == ["u0", "a0", "k0-later", "a1", "k0-result", "c1", "g1"]


def test_a_late_answer_a_held_thought_follows_opens_as_its_event_ahead_of_what_is_open() -> None:
    call = {"id": "k0", "type": "function", "function": {"name": "ask", "arguments": "{}"}}
    asked = {"id": "a0", "role": "assistant", "toolCalls": [call]}
    stored = [asked, {"id": "g0", "role": "reasoning", "content": "hm"}]
    answer = {"type": "TOOL_CALL_RESULT", "messageId": "r0", "toolCallId": "k0", "content": "ok"}
    answer |= {"role": "tool", "subagentRunId": "s1", "metadata": {"m": 1}}
    sealed = {"type": "REASONING_ENCRYPTED_VALUE", "subtype": "message", "entityId": "r0"}
    sealed |= {"encryptedValue": "sealed"}
    run = [SUBAGENT_RUN[0], *_said("m1")[:1], answer, sealed, *_said("m1")[1:]]

    head, _ = replay_head(log_of(run), stored, after=4)

    assert [m["id"] for m in head[1]["messages"]] == ["a0", "g0", "m1"]
    assert head[2:] == [answer, sealed, run[1]]


def test_a_late_answer_under_the_id_of_the_runs_own_text_still_opens_the_replay() -> None:
    call = {"id": "k0", "type": "function", "function": {"name": "ask", "arguments": "{}"}}
    asked = {"id": "a0", "role": "assistant", "toolCalls": [call]}
    stored = [asked, {"id": "a1", "role": "assistant", "content": "hi"}]
    answer = {"type": "TOOL_CALL_RESULT", "messageId": "m1", "toolCallId": "k0", "content": "ok"}
    run = [SUBAGENT_RUN[0], *_said("m1"), answer]

    head, cut = replay_head(log_of([*run, *_thought("g1")]), stored, after=len(run))

    client = ClientFold(head[1]["messages"])
    for event in head[2:]:
        client.add(event)
    assert cut == len(run)
    assert {m["id"] for m in client.messages} == {"a0", "m1", "a1", "g1"}


def _start_k1(**start: Any) -> dict[str, Any]:
    return {"type": "TOOL_CALL_START", "toolCallId": "k1", "toolCallName": "ask"} | start


def test_a_call_naming_no_parent_does_not_land_in_a_stored_message_without_an_id() -> None:
    stored = [{"role": "assistant", "content": "a"}, {"id": "x", "role": "user", "content": "b"}]
    run = [SUBAGENT_RUN[0], _start_k1(), _answer_k1()]

    head, _ = replay_head(log_of(run), stored, after=len(run))

    messages = head[1]["messages"]
    assert messages[:2] == stored
    assert [m["id"] for m in messages[2:]] == ["k1", "k1-result"]


def test_an_answer_among_stored_messages_is_left_to_its_event_with_the_call_it_needs() -> None:
    stored = [{"id": "a1", "role": "assistant", "content": "a"}, {"id": "u1", "role": "user"}]
    asked = [_start_k1(parentMessageId="a1"), {"type": "TOOL_CALL_END", "toolCallId": "k1"}]
    run = [SUBAGENT_RUN[0], *asked, _answer_k1(), _drawn("a1"), *_thought("g1")]

    head, _ = replay_head(log_of(run), stored, after=3)

    messages = head[1]["messages"]
    assert [m["id"] for m in messages] == ["a1", "u1", "g1"]
    assert [c["id"] for c in messages[0]["toolCalls"]] == ["k1"]


def test_a_run_that_writes_to_a_stored_call_leaves_the_stored_row_alone() -> None:
    call = {"id": "k1", "type": "function", "function": {"name": "old", "arguments": "{1}"}}
    stored = [{"id": "a1", "role": "assistant", "toolCalls": [call]}]
    before = deepcopy(stored)
    args = {"type": "TOOL_CALL_ARGS", "toolCallId": "k1", "delta": "{2}"}
    run = [SUBAGENT_RUN[0], _encrypted("message", "a1"), _start_k1(parentMessageId="a1"), args]

    head, _ = replay_head(log_of(run), stored, after=len(run))

    function = head[1]["messages"][0]["toolCalls"][0]["function"]
    assert (function, stored) == ({"name": "ask", "arguments": "{2}"}, before)


def test_a_run_that_starts_an_echoed_message_again_leaves_its_log_alone() -> None:
    sent = {"messages": [{"id": "a1", "role": "assistant", "content": "earlier"}]}
    start = {"type": "TEXT_MESSAGE_START", "messageId": "a1", "metadata": {"model": "m"}}
    log = log_of([SUBAGENT_RUN[0] | {"input": sent}, start])
    before = deepcopy(log)

    replay_head(log, [], after=2)

    assert log == before


@pytest.mark.parametrize("named", [{}, {"messageId": ["a1"]}], ids=["no id", "a list"])
def test_a_drawing_with_no_usable_id_in_a_saved_run_leaves_the_replay_standing(
    named: dict[str, Any],
) -> None:
    drawing = {"type": "ACTIVITY_SNAPSHOT", "activityType": "chart", "content": {}} | named
    stored = [_PROMPT, {"id": "m1", "role": "assistant", "content": "hi"}]

    head, _ = replay_head(_own_run(*_said("m1"), drawing, echoed=[_PROMPT]), stored, after=99)

    assert [m["id"] for m in head[1]["messages"]] == ["u1", "m1"]


def test_a_row_that_kept_the_text_a_run_drew_over_still_opens_with_that_text() -> None:
    text = {"id": "a1", "role": "assistant", "content": "earlier"}
    run = [_start_k1(parentMessageId="a1"), _drawn("a1"), *_said("m1")]
    stored = [text, _PROMPT, {"id": "m1", "role": "assistant", "content": "hi"}]

    head, _ = replay_head(_own_run(*run, echoed=[_PROMPT]), stored, after=0)

    assert head[1]["messages"][0]["content"] == "earlier"


def test_an_earlier_drawing_a_saved_run_redrew_uncalled_opens_as_that_drawing() -> None:
    stored = [_activity("c1"), _PROMPT, {"id": "m1", "role": "assistant", "content": "hi"}]

    head, _ = replay_head(_own_run(_drawn("c1"), *_said("m1"), echoed=[_PROMPT]), stored, after=0)

    assert head[1]["messages"][0] is stored[0]


def _in_s1(*events: dict[str, Any]) -> list[dict[str, Any]]:
    return [SUBAGENT_RUN[2], *events, SUBAGENT_RUN[19]]


def _call(call_id: str, name: str = "ask", **start: Any) -> list[dict[str, Any]]:
    return [
        {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": name, **start},
        {"type": "TOOL_CALL_END", "toolCallId": call_id},
    ]


def _calling(message_id: str, *call_ids: str, **more: Any) -> dict[str, Any]:
    function = {"name": "ask", "arguments": ""}
    calls = [{"id": k, "type": "function", "function": function} for k in call_ids]
    return {"id": message_id, "role": "assistant", "toolCalls": calls} | more


def _result(call_id: str, message_id: str | None = None) -> dict[str, Any]:
    result = {"id": message_id or f"{call_id}-result", "role": "tool"}
    return result | {"toolCallId": call_id, "content": "ok"}


_SPOKEN = {"id": "a1", "role": "assistant", "content": "earlier"}


def test_a_message_a_coming_drawing_takes_opens_as_that_drawing_blank() -> None:
    run = _in_s1(
        _drawn("a1", replace=False) | {"activityType": "list"},
        _drawn("a1", metadata={"y": 1}, **_S) | {"activityType": "table"},
        _drawn("a1", **_S),
        *_call("k1", parentMessageId="a1", **_S),
    )

    messages = _replayed(run, [_SPOKEN], after=0)

    blank = {"id": "a1", "role": "activity", "activityType": "table", "content": {}, **_S}
    assert messages == [blank]


def test_a_stand_in_keeps_its_own_call_as_first_made() -> None:
    again = _call("a1", parentMessageId="a1")
    run = [*_call("a1", "tell"), *again, _drawn("a1")]

    [message] = _replayed(run, after=0)

    assert message["toolCalls"][0]["function"] == {"name": "tell", "arguments": ""}


def test_a_stand_in_carries_nothing_a_later_start_of_its_message_brings() -> None:
    start, *rest = _said("m1")
    run = [start, *rest, start | {"metadata": {"k": 1}}, *rest, _drawn("m1")]

    messages = _replayed(run, after=0)

    assert messages == [{"id": "m1", "role": "assistant", "content": ""}]


def test_a_call_drawn_over_under_its_own_id_opens_blank_of_its_arguments() -> None:
    start, end = _call("a1")
    args = {"type": "TOOL_CALL_ARGS", "toolCallId": "a1", "delta": '{"a":1}'}

    messages = _replayed([start, args, _drawn("a1"), end], after=4)

    assert messages == [_calling("a1", "a1") | {"content": ""}]


def test_a_call_added_back_keeps_its_messages_owner_and_sends_no_empty_arguments() -> None:
    stored = [_result("k1"), _calling("a1", "k1", **_S)]

    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *_said("m1")]), stored, after=0)

    assert _types(head[2:]) == ["TOOL_CALL_START", "TOOL_CALL_END"]
    assert head[2]["subagentRunId"] == "s1"


def test_answers_standing_together_after_their_message_leave_its_calls_on_it() -> None:
    again = _result("k0", "k0-again")
    stored = [_calling("a1", "k0", "k1"), _result("k0"), again, _result("k1")]

    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *_said("m1")]), stored, after=0)

    assert head[1]["messages"] == stored
    assert head[2:] == []


def test_a_drawing_no_call_of_the_run_named_opens_as_the_row_holds_it() -> None:
    uncalled = _activity("d1", metadata={"x": 2})
    later = {"id": "u9", "role": "user", "content": "later"}
    stored = [_activity("c0", **_S), uncalled, _calling("k2", "k2", **_S), later]
    run = _in_s1(
        *_call("k2", parentMessageId="c0", **_S),
        _drawn("d1", metadata={"x": 2}),
        _drawn("c0", **_S),
    )

    assert uncalled in _replayed(run, stored, after=0)


def _expired(*_: object) -> None:
    raise TimeoutError


def test_a_result_and_a_call_started_over_drawings_open_a_replay_from_every_seq() -> None:
    call = _calling("a1", "k0") | {"content": "earlier"}
    held = {"id": "u0", "role": "user", "content": "p"}
    run = [
        {"type": "TOOL_CALL_RESULT", "messageId": "k0-r", "toolCallId": "k0", "content": "ok"},
        _drawn("a1"),
        _call("k0")[0],
        _drawn("k0"),
        _call("k0")[1],
        *_call("k0", parentMessageId="a1"),
        _drawn("a1", replace=False),
    ]
    log = _own_run(*run, echoed=[held, call])

    previous = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(10)  # An opening that never settles fails here rather than hanging the run.
    try:
        heads = [replay_head(log, [call], after=after)[0] for after in range(len(log) + 1)]
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)

    assert {head[0]["type"] for head in heads} == {"RUN_STARTED"}


def _answered(message_id: str, call_id: str) -> dict[str, Any]:
    event = {"type": "TOOL_CALL_RESULT", "messageId": message_id, "toolCallId": call_id}
    return event | {"content": "ok"}


def _to_no_call(i: int) -> list[dict[str, Any]]:
    return [_answered(f"r{i}", f"z{i}"), *_call(f"q{i}"), _answered(f"s{i}", f"q{i}")]


def _to_a_call_drawn_over(i: int) -> list[dict[str, Any]]:
    call = _call(f"q{i}", parentMessageId=f"m{i}")
    return [*call, _drawn(f"m{i}"), _answered(f"s{i}", f"q{i}")]


@pytest.mark.parametrize("answer", [_to_no_call, _to_a_call_drawn_over])
def test_answers_no_call_holds_are_settled_without_a_fold_for_each(
    answer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folds: list[ClientFold] = []
    begin = ClientFold.__init__

    def counted(self: ClientFold, *args: Any, **kwargs: Any) -> None:
        folds.append(self)
        begin(self, *args, **kwargs)

    monkeypatch.setattr(ClientFold, "__init__", counted)
    thought = {"type": "REASONING_MESSAGE_START", "messageId": "g", "role": "reasoning"}
    counts = []
    for answers in (3, 12):
        folds.clear()
        _replayed([*(e for i in range(answers) for e in answer(i)), thought], after=0)
        counts.append(len(folds))

    assert counts[0] == counts[1]


def test_both_answers_to_a_call_two_messages_ask_for_a_while_open_the_replay() -> None:
    answers = [_answered("r1", "m1"), _answered("r2", "m1")]
    run = [*answers, _drawn("a1"), *_call("m1"), _drawn("c1")]

    messages = _replayed(run, [_calling("a1", "m1")], after=0)

    assert [m["id"] for m in messages] == ["a1", "r1", "r2", "m1", "c1"]


def test_an_id_the_run_leaves_on_two_messages_keeps_every_answer_in_the_opening() -> None:
    stored = [_calling("a0", "k2"), _calling("a1", "k2")]
    answers = [_answered("x2", "k2"), _answered("r1", "k3"), _answered("m2", "k2")]
    thought = {"type": "REASONING_MESSAGE_START", "messageId": "gz", "role": "reasoning"}

    messages = _replayed([_drawn("m2"), *answers, thought], stored, after=2)

    assert [m["id"] for m in messages] == ["a0", "a1", "m2", "x2", "r1", "gz"]


_PROMPT = {"id": "u1", "role": "user", "content": "hi"}


@pytest.mark.parametrize(
    ("run", "stored", "after", "ids"),
    [
        (
            [_answered("x", "k0"), _drawn("x")],
            [_calling("a0", "k0"), _PROMPT],
            2,
            ["a0", "x", "u1"],
        ),
        (
            [_answered("x", "k0"), _answered("y", "k0"), *_said("m1")],
            [_calling("a0", "k0"), _calling("a1", "k0"), _PROMPT],
            3,
            ["a0", "y", "a1", "x", "u1"],
        ),
    ],
    ids=["the run then draws over", "its own event would put elsewhere"],
)
def test_a_late_answer_stays_in_the_snapshot_when(
    run: list[dict[str, Any]], stored: list[dict[str, Any]], after: int, ids: list[str]
) -> None:
    head, _ = replay_head(log_of([SUBAGENT_RUN[0], *run]), stored, after=after)

    assert [m["id"] for m in head[1]["messages"]] == ids
    assert head[2:] == []


def test_a_call_answered_before_it_was_asked_is_sent_with_its_sealed_value() -> None:
    sealed = _encrypted("tool-call", "k0")
    run = [SUBAGENT_RUN[0], _answered("r0", "k0"), *_call("k0"), sealed]

    head, _ = replay_head(log_of(run), [], after=len(run))

    assert [m["id"] for m in head[1]["messages"]] == ["r0", "k0"]
    assert _types(head[2:]) == ["TOOL_CALL_START", "TOOL_CALL_END", "REASONING_ENCRYPTED_VALUE"]
    assert head[-1] == sealed


def test_a_subagents_call_onto_an_open_calls_drawn_over_message_empties_the_opening() -> None:
    start, end = _call("k0")
    onto = _call("k1", parentMessageId="k0", **_S)

    assert _replayed([start, _drawn("k0"), *onto, end], after=0) == []


def test_a_call_two_messages_hold_leaves_the_one_the_run_drew_over_as_its_drawing() -> None:
    stored = [_calling("a1", "k0"), _calling("a2", "k0"), _PROMPT, _result("k0")]
    run = [SUBAGENT_RUN[0], *_call("k1", parentMessageId="a1"), _drawn("a1")]

    head, _ = replay_head(log_of(run), stored, after=3)

    blank = {**_activity("a1"), "content": {}}
    assert head[1]["messages"] == [blank, {**stored[1], "toolCalls": []}, *stored[2:]]
    assert _types(head[2:]) == ["TOOL_CALL_START", "TOOL_CALL_END"]
    assert head[2]["parentMessageId"] == "a2"
