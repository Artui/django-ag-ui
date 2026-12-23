from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.agent import test_replay_against_client as against_client
from tests.agent.test_replay_against_client import (
    _begin,
    _chart,
    _every_cut,
    _finish,
    _op,
    _opened_call,
    _patch,
)

pytestmark = against_client.pytestmark

_FIRST = {"subagentRunId": "s1"}
_SECOND = {"subagentRunId": "s2"}


def _started(run_id: str) -> dict[str, Any]:
    return {"type": "SUBAGENT_STARTED", "subagentRunId": run_id, "name": "helper"}


def _ended(run_id: str) -> dict[str, Any]:
    return {"type": "SUBAGENT_FINISHED", "subagentRunId": run_id}


def _thought(message_id: str) -> list[dict[str, Any]]:
    events = [
        {"type": "REASONING_START"},
        {"type": "REASONING_MESSAGE_START", "role": "reasoning"},
        {"type": "REASONING_MESSAGE_CONTENT", "delta": "hmm"},
        {"type": "REASONING_MESSAGE_END"},
        {"type": "REASONING_END"},
    ]
    return [event | {"messageId": message_id} | _FIRST for event in events]


def test_an_activity_redrawn_then_replaced_by_another_subagent_keeps_its_tags(
    tmp_path: Path,
) -> None:
    start, args, end = _opened_call("k1", "m1")
    run = [
        *_begin(),
        start,
        args,
        _started("s1"),
        _chart("m1", [1], metadata={"a": 1}, **_FIRST),
        _started("s2"),
        _chart("m1", [2], metadata={"b": 2}, **_SECOND),
        _ended("s2"),
        _ended("s1"),
        end,
        *_finish(),
    ]

    (message,) = _every_cut(run, [], tmp_path)

    assert (message["role"], message["content"]["series"][0]["points"]) == ("activity", [2])
    assert (message["metadata"], message["subagentRunId"]) == ({"a": 1, "b": 2}, "s2")


def test_an_activity_redrawn_then_patched_around_a_thought_keeps_its_tags(tmp_path: Path) -> None:
    start, args, end = _opened_call("k1", "m1")
    points = "/series/0/points"
    run = [
        *_begin(),
        start,
        args,
        _started("s1"),
        _chart("m1", [1], metadata={"a": 1}, **_FIRST),
        _patch("m1", _op("replace", points, value=[2]), metadata={"b": 2}, **_FIRST),
        *_thought("r1"),
        _patch("m1", _op("replace", points, value=[3]), **_FIRST),
        _ended("s1"),
        end,
        *_finish(),
    ]

    message, thought = _every_cut(run, [], tmp_path)

    assert (message["role"], message["content"]["series"][0]["points"]) == ("activity", [3])
    assert (message["metadata"], message["subagentRunId"]) == ({"a": 1, "b": 2}, "s1")
    assert (thought["role"], thought["content"]) == ("reasoning", "hmm")
