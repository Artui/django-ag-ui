from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from pydantic_ai import Agent
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents

from django_ag_ui import SubAgentObserver
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.replay_head import replay_head
from tests.agent.test_a_replay_goes_by_what_its_thread_became import NAMELESS
from tests.agent.test_a_replay_starts_where_the_run_did import _CutShort, _ran
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _ids,
    _opening,
    _posted,
    _replayed,
    _saved,
)
from tests.agent.test_events_view import _server
from tests.agent.test_replay_head import _Client, log_of
from tests.stored_messages import load_messages, save_messages

_S1, _S2 = {"subagentRunId": "s1"}, {"subagentRunId": "s2"}
_U0 = {"id": "u0", "role": "user", "content": "before"}
_U1 = {"id": "u1", "role": "user", "content": "now"}
_CHART = {"id": "x1", "role": "activity", "activityType": "chart", "content": {"points": 1}}
_THOUGHT = {"id": "g1", "role": "reasoning", "content": "hm"}
_SAID = {"id": "a1", "role": "assistant", "content": "earlier"}


def _asking(message_id: str, *calls: str, **more: Any) -> dict[str, Any]:
    function = {"name": "look", "arguments": '{"n": 1}'}
    asked = [{"id": call, "type": "function", "function": function} for call in calls]
    return {"id": message_id, "role": "assistant", "toolCalls": asked, **more}


def _answer(message_id: str, call_id: str, **more: Any) -> dict[str, Any]:
    return {"id": message_id, "role": "tool", "toolCallId": call_id, "content": "one", **more}


def _call(call_id: str, **more: Any) -> list[dict[str, Any]]:
    owner = {k: v for k, v in more.items() if k == "subagentRunId"}
    return [
        {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "look", **more},
        {"type": "TOOL_CALL_ARGS", "toolCallId": call_id, "delta": '{"n": 2}', **owner},
        {"type": "TOOL_CALL_END", "toolCallId": call_id, **owner},
        {
            "type": "TOOL_CALL_RESULT",
            "messageId": "r9",
            "toolCallId": call_id,
            "role": "tool",
            "content": "two",
            **owner,
        },
    ]


def _run(*events: dict[str, Any]) -> list[dict[str, Any]]:
    """A run whose sub-agent ``s2`` sends the ``events`` in its name, before the main agent's."""
    begun = {"type": "SUBAGENT_STARTED", "name": "helper", **_S2}
    return [
        {"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"},
        begun,
        *(e for e in events if "subagentRunId" in e),
        {"type": "SUBAGENT_FINISHED", **_S2},
        {"type": "TEXT_MESSAGE_START", "messageId": "m9", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m9", "delta": "done"},
        {"type": "TEXT_MESSAGE_END", "messageId": "m9"},
        *(e for e in events if "subagentRunId" not in e),
        {"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"},
    ]


_THEIRS = [_U0, _asking("k1", "k1", **_S1), _answer("r1", "k1", **_S1), _U1]
# What each run begins on, its events, and the ids a client that rejoins it whole then shows.
TAKEN_CALLS: dict[str, tuple[list[Any], list[Any], list[str]]] = {
    "another-subagents": (_THEIRS, _run(*_call("k1", **_S2)), ["u0", "u1", "k1", "r9", "m9"]),
    "the-main-agents": (
        [_U0, _asking("a1", "k1"), _answer("r1", "k1"), _U1],
        _run(*_call("k1", **_S2)),
        ["u0", "u1", "k1", "r9", "m9"],
    ),
    "by-the-main-agent": (
        _THEIRS,
        _run(*_call("k1", parentMessageId="m9")),
        ["u0", "u1", "m9", "r9"],
    ),
}
_TEXT = {"messageId": "a1", **_S2}
_HM = {"messageId": "g1", **_S2}
_PATCH = {"op": "add", "path": "/title", "value": "t"}
# Earlier messages that a sub-agent's events reach though another agent holds them.
REACHED: dict[str, tuple[list[Any], list[Any]]] = {
    "parent": ([_U0, _SAID, _U1], _run(*_call("k2", parentMessageId="a1", **_S2))),
    "drawing": (
        [_U0, _SAID, _CHART, _U1],
        _run(
            {"type": "ACTIVITY_DELTA", "messageId": "x1", "activityType": "chart"}
            | {"patch": [_PATCH], **_S2}
        ),
    ),
    "text": (
        [_U0, _SAID, _U1],
        _run(
            {"type": "TEXT_MESSAGE_START", "role": "assistant", **_TEXT},
            {"type": "TEXT_MESSAGE_CONTENT", "delta": " and more", **_TEXT},
            {"type": "TEXT_MESSAGE_END", **_TEXT},
        ),
    ),
    "thought": (
        [_U0, _THOUGHT, _SAID, _U1],
        _run(
            {"type": "REASONING_MESSAGE_START", "role": "reasoning", **_HM},
            {"type": "REASONING_MESSAGE_CONTENT", "delta": " so", **_HM},
            {"type": "REASONING_MESSAGE_END", **_HM},
        ),
    ),
}
# A run that answers an earlier call before a sub-agent's call takes its id.
_ANSWERED = _run(*_call("k1", **_S2))
_ANSWERED.insert(1, {"type": "TOOL_CALL_RESULT", "toolCallId": "k1", "messageId": "r1"})
_ANSWERED[1] |= {"role": "tool", "content": "one"}
ANSWERED_FIRST: tuple[list[Any], list[Any]] = ([_U0, _asking("a1", "k1")], _ANSWERED)
# A sub-agent's call that the main agent starts again, from a message the thread holds.
SHARED_IN_THE_RUN: tuple[list[Any], list[Any]] = (
    [_U0, _SAID, _U1],
    _run(*_call("k2", **_S2), *_call("k2", parentMessageId="a1")),
)


# One id a sub-agent's call and the main agent's both hold, which the main agent starts again.
_MINE = [_asking("a0", "k1"), _answer("r0", "k1")]
_HELPERS = [_asking("k1", "k1", **_S1), _answer("r1", "k1", **_S1)]
HELD_TWICE: tuple[list[Any], list[Any], list[str]] = (
    [_U0, *_MINE, _SAID, *_HELPERS, _U1],
    _run(*_call("k1", parentMessageId="m9")),
    ["u0", "a0", "r0", "a1", "u1"],
)


def held(events: list[dict[str, Any]]) -> ClientFold:
    """What a client that started empty holds after a replay's ``events``."""
    client = _Client(_opening(events))
    for event in events[2:]:
        client.add(event)
    return client


async def _replay(
    before: list[Any], run: list[Any], monkeypatch: pytest.MonkeyPatch, lacks: int = 0
) -> list[dict[str, Any]]:
    """A replay of ``run`` whose first read lacks its last ``lacks`` events, as mid-run."""
    run_store = DefaultRunStore()
    await _saved([m for m in before if "subagentRunId" not in m][:-1])
    await _ran(_server(TestModel(), run_store), run, before, monkeypatch)
    return await _replayed(_server(TestModel(), _CutShort(run_store, lacks)))


@pytest.mark.parametrize("shape", TAKEN_CALLS)
@pytest.mark.django_db(transaction=True)
async def test_an_earlier_call_whose_id_another_agent_takes_is_left_out(
    shape: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run, shown = TAKEN_CALLS[shape]

    events = await _replay(before, run, monkeypatch)

    assert _opening(events) == [_U0, _U1]
    assert events[2:] == run[1:]
    client = held(events)
    assert _ids(client.messages) == shown
    asked = [c for m in client.messages for c in m.get("toolCalls") or ()]
    assert [(c["id"], c["function"]["arguments"]) for c in asked] == [("k1", '{"n": 2}')]


@pytest.mark.parametrize("shape", TAKEN_CALLS)
@pytest.mark.django_db(transaction=True)
async def test_a_call_taken_after_the_replay_opened_is_sent_as_the_earlier_one(
    shape: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run, _ = TAKEN_CALLS[shape]
    start = next(i for i, e in enumerate(run) if e["type"] == "TOOL_CALL_START")

    events = await _replay(before, run, monkeypatch, lacks=len(run) - start)

    assert _opening(events) == before
    unowned = [
        {k: v for k, v in e.items() if k not in ("subagentRunId", "parentMessageId")}
        for e in run[start : start + 3]
    ]
    assert events[start + 1 : start + 4] == unowned
    assert events[start + 4 :] == run[start + 3 :]
    assert _ids(held(events).messages) == ["u0", before[1]["id"], "r1", "r9", "u1", "m9"]


@pytest.mark.parametrize("shape", REACHED)
@pytest.mark.django_db(transaction=True)
async def test_an_event_that_reaches_another_agents_message_is_sent_without_its_agent(
    shape: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run = REACHED[shape]

    events = await _replay(before, run, monkeypatch)

    assert _opening(events) == before
    named = [e for e in run[2:-5] if e["type"] != "TOOL_CALL_RESULT"]
    unowned = [{k: v for k, v in e.items() if k != "subagentRunId"} for e in named]
    assert events[3 : 3 + len(named)] == unowned
    assert events[3 + len(named) :] == run[2 + len(named) :]


def test_an_earlier_call_the_run_answers_before_its_id_is_taken_stays() -> None:
    thread, run = ANSWERED_FIRST

    head, fold = replay_head(log_of(run), [], thread)

    sent = [fold.sent(event) for event in run[1:]]
    assert head[1]["messages"] == thread
    assert [e.get("subagentRunId") for e in sent[2:6]] == [None, None, None, "s2"]
    assert _ids(fold.messages) == ["u0", "a1", "r1", "r9", "m9"]


def test_a_sub_agents_call_the_main_agent_starts_again_is_sent_without_its_parent() -> None:
    thread, run = SHARED_IN_THE_RUN
    again = next(i for i, e in enumerate(run) if "parentMessageId" in e)

    _, fold = replay_head(log_of(run), [], thread)

    sent = [run[0], *(fold.sent(event) for event in run[1:])]
    assert "parentMessageId" not in sent[again]
    assert [*sent[:again], *sent[again + 1 :]] == [*run[:again], *run[again + 1 :]]


def test_only_the_taken_call_leaves_a_message_that_says_or_asks_more() -> None:
    texts = [{**_asking("a1", "k1", "k2"), "content": "looking"}, _answer("r2", "k2")]
    texts += [_asking("a2", "k1", "k3"), _answer("r3", "k3")]
    thread = [_U0, _asking("a0", "k1", content="so"), _answer("r1", "k1"), *texts, _U1]

    head, _ = replay_head(log_of(_run(*_call("k1", **_S2))), [], thread)

    kept = {**_asking("a1", "k2"), "content": "looking"}
    said = {"id": "a0", "role": "assistant", "content": "so"}
    assert head[1]["messages"] == [
        *(_U0, said, kept, _answer("r2", "k2"), _asking("a2", "k3"), _answer("r3", "k3"), _U1)
    ]


def test_a_call_that_names_an_answer_keeps_its_agent_unless_its_id_is_taken() -> None:
    thread = [_U0, _asking("a1", "k1"), _answer("r1", "k1"), _U1]
    for call_id, owner in (("k2", _S2), ("k1", {})):
        _, fold = replay_head(log_of(_run()), [], thread)

        sent = [fold.sent(event) for event in _call(call_id, parentMessageId="r1", **_S2)]

        start = {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": "look"}
        assert sent[0] == {**start, **owner}
        assert ["subagentRunId" in event for event in sent[1:3]] == [bool(owner)] * 2


def test_a_drawing_a_sub_agent_makes_and_patches_still_opens_as_a_blank() -> None:
    drawn = {**_CHART, "type": "ACTIVITY_SNAPSHOT", "messageId": "x5"}
    patched = {"type": "ACTIVITY_DELTA", "messageId": "x5", "patch": [_PATCH]}
    thought = {"type": "REASONING_MESSAGE_START", "messageId": "g5", "role": "reasoning"}
    run = _run(*({**event, **_S2} for event in (drawn, patched, thought)))

    head, fold = replay_head(log_of(run), [], [_U0, _U1])

    assert _ids(head[1]["messages"]) == ["u0", "u1", "x5", "g5"]
    assert [fold.sent(event) for event in run[1:]] == run[1:]


def test_a_call_its_own_agent_starts_again_stays_in_the_opening() -> None:
    for owner in ({}, _S2):
        thread = [_U0, _asking("k1", "k1", **owner), _answer("r1", "k1", **owner), _U1]
        run = _run(*_call("k1", **owner))

        head, fold = replay_head(log_of(run), [], thread)

        assert head[1]["messages"] == thread
        assert [fold.sent(event) for event in run[1:]] == run[1:]


@pytest.mark.django_db(transaction=True)
async def test_only_the_taken_call_and_its_answer_leave_where_two_agents_hold_one_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before, run, shown = HELD_TWICE

    events = await _replay(before, run, monkeypatch)

    assert _ids(_opening(events)) == shown
    assert _opening(events)[1:3] == _MINE


@pytest.mark.parametrize(
    ("owner", "kept"),
    [({}, _MINE), (_S1, _HELPERS), (_S2, [])],
    ids=["by the main agent", "by the sub-agent", "by a third"],
)
def test_the_agent_that_starts_an_id_again_keeps_its_own_call(
    owner: dict[str, Any], kept: list[dict[str, Any]]
) -> None:
    thread = [_U0, *_MINE, *_HELPERS, _U1]

    head, _ = replay_head(log_of(_run(*_call("k1", **owner))), [], thread)

    assert head[1]["messages"] == [_U0, *kept, _U1]


def test_an_answer_to_an_id_no_call_is_left_under_goes_whoever_gave_it() -> None:
    # As a client holds it after a sub-agent used the main agent's id: two answers, one call.
    thread = [_U0, *_MINE, _answer("r1", "k1", **_S1), _U1]

    head, _ = replay_head(log_of(_run(*_call("k1", **_S2))), [], thread)

    assert head[1]["messages"] == [_U0, _U1]


async def _rewritten(
    before: list[Any], row: list[Any], monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """What a rejoin opens with after ``s2`` took ``k1`` and a host left ``row`` of the thread."""
    run_store = DefaultRunStore()
    await _saved([m for m in before if "subagentRunId" not in m][:-1])
    await _ran(_server(TestModel(), run_store), _run(*_call("k1", **_S2)), before, monkeypatch)
    await save_messages("t1", row)
    return _opening(await _replayed(_server(TestModel(), run_store)))


@pytest.mark.django_db(transaction=True)
async def test_a_removed_chart_stays_out_though_a_later_sub_agent_reuses_a_call_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = [_U0, _asking("d", "d1"), _answer("rd", "d1"), *_HELPERS, _CHART, _SAID, _U1]

    assert await _rewritten(before, [_U1], monkeypatch) == [_U1]


@pytest.mark.django_db(transaction=True)
async def test_an_edited_message_opens_as_edited_though_a_sub_agent_reuses_its_call_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = {**_asking("a0", "k1"), "content": "the secret is 7"}
    edited = {**said, "content": "[redacted]"}
    before = [_U0, said, _answer("r0", "k1"), _U1]

    opening = await _rewritten(before, [_U0, edited, _answer("r0", "k1"), _U1], monkeypatch)

    assert opening == [_U0, {"id": "a0", "role": "assistant", "content": "[redacted]"}, _U1]


def _scripted(*steps: Any) -> FunctionModel:
    left = list(steps)

    async def stream(messages: list[Any], info: Any) -> Any:
        yield left.pop(0)

    return FunctionModel(stream_function=stream)


def _look(phrase: str) -> str:
    return f"found {phrase}"


def _calls(name: str, call_id: str, **args: str) -> dict[int, DeltaToolCall]:
    return {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)}


_TASK = {"agent_name": "researcher", "task": "Find it."}


def _delegating(child: FunctionModel, parent: FunctionModel) -> AGUIServer:
    helper = Agent(child, name="researcher", toolsets=[FunctionToolset([_look])])
    delegates = SubAgents(agents=[SubAgent(helper)], agent_folders=None)
    return _server(parent, DefaultRunStore(), capabilities=[SubAgentObserver(delegates)])


async def beside_a_nameless_message() -> list[dict[str, Any]]:
    """A replay of a delegation once a host added a message with no id to the thread."""
    child = _scripted(_calls("_look", "sub-1", phrase="one"), "ok")
    parent = _scripted(_calls("delegate_task", "call-1", **_TASK), "One.")
    server = _delegating(child, parent)
    await _posted(server, [_U0])
    await save_messages("t1", [*await load_messages("t1"), NAMELESS])
    return await _replayed(server)


@pytest.mark.django_db(transaction=True)
async def test_a_sub_agents_call_keeps_its_agent_beside_a_message_without_an_id() -> None:
    events = await beside_a_nameless_message()

    theirs = [e.get("subagentRunId") for e in events if e.get("toolCallId") == "sub-1"]
    assert theirs == ["subagent-call-1"] * 4


@pytest.mark.django_db(transaction=True)
async def test_a_second_delegation_whose_agent_repeats_a_call_id_shows_its_own_call() -> None:
    child = _scripted(
        _calls("_look", "sub-1", phrase="one"), "ok", _calls("_look", "sub-1", phrase="two"), "ok"
    )
    parent = _scripted(
        _calls("delegate_task", "call-1", **_TASK),
        "One.",
        _calls("delegate_task", "call-2", **_TASK),
        "Two.",
    )
    server = _delegating(child, parent)
    await _posted(server, [_U0])
    first = held(await _replayed(server)).messages
    await _posted(server, [*first, _U1], "r2")

    events = await _replayed(server)

    assert [m["subagentRunId"] for m in first if "subagentRunId" in m] == ["subagent-call-1"] * 2
    assert _opening(events) == [*(m for m in first if "subagentRunId" not in m), _U1]
    theirs = [m for m in held(events).messages if "subagentRunId" in m]
    assert [(m["role"], m["subagentRunId"]) for m in theirs] == [
        ("assistant", "subagent-call-2"),
        ("tool", "subagent-call-2"),
    ]
    assert "two" in theirs[1]["content"]
