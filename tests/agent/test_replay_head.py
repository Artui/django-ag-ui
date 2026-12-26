from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.client_fold import ClientFold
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


def _shape(messages: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (m.get("id"), m["role"], *(c["id"] for c in m.get("toolCalls") or ())) for m in messages
    ]


def _replayed(
    log: list[RunLogEntry], stored: list[dict[str, Any]], thread: list[dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[tuple[Any, ...]]]:
    """What the replay's snapshot holds, and what its events then leave a client with."""
    (started, snapshot), held = replay_head(log, stored, thread)
    client = ClientFold(snapshot["messages"])
    for entry in log[1:]:
        client.add(held.sent(entry.event))
    assert started["type"] == "RUN_STARTED"
    assert "input" not in started
    return snapshot["messages"], _shape(client.messages)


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
        assert held == _shape(case["held"])


# The row lacked a message as these began, or keeps too little of them once they are saved.
_SHORT_AT_FIRST = ("answer-row", "thought-drawn-over", "j")
_SHORT_ONCE_SAVED = ("e", "unanswered-call", "thought-drawn-over", "j")


@pytest.mark.parametrize("shape", _LOGS)
def test_a_log_an_older_release_wrote_replays_from_the_stored_row(shape: str) -> None:
    case = _LOGS[shape]
    log, due = log_of(case["log"]), _shape(case["held"])

    _, at_first = _replayed(log, case["row"], None)
    _, once_saved = _replayed(log, case["held"], None)

    assert (at_first == due) is (shape not in _SHORT_AT_FIRST)
    assert (once_saved == due) is (shape not in _SHORT_ONCE_SAVED)


def test_the_snapshot_owns_every_drawing_and_says_nothing_of_the_runs_input() -> None:
    log = _run(_text("m1"), echoed=[_user()])
    before = deepcopy([entry.event for entry in log])

    [started, snapshot], _ = replay_head(log, [], [_user()])

    assert started == SUBAGENT_RUN[0]
    assert snapshot == {
        "type": "MESSAGES_SNAPSHOT",
        "messages": [_user()],
        "metadata": {"@ag-ui/client": {"authoritativeActivityTypes": None}},
    }
    assert [entry.event for entry in log] == before
