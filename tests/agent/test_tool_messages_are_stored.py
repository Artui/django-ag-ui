from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from ag_ui.core import (
    BaseEvent,
    ReasoningEndEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    TextMessageChunkEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from django.test import override_settings
from pydantic_ai import Agent, RunContext, ToolReturn
from pydantic_ai.messages import CustomEvent, ModelMessage
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel

from tests.agent.test_stored_ids_match_the_stream import (
    USER_TURN,
    _assert_unique,
    _run,
    _session,
    _Store,
)

MARK = "sent_by_tool"
_STARTS = ("TEXT_MESSAGE_START", "REASONING_MESSAGE_START", "TOOL_CALL_RESULT")


def said(message_id: str = "m1", text: str = "from the tool", **start: Any) -> list[BaseEvent]:
    return [
        TextMessageStartEvent(message_id=message_id, **start),
        TextMessageContentEvent(message_id=message_id, delta=text[:4]),
        TextMessageContentEvent(message_id=message_id, delta=text[4:]),
        TextMessageEndEvent(message_id=message_id),
    ]


def thought(message_id: str = "m1", span: str | None = None) -> list[BaseEvent]:
    span = message_id if span is None else span
    return [
        ReasoningStartEvent(message_id=span),
        ReasoningMessageStartEvent(message_id=message_id),
        ReasoningMessageContentEvent(message_id=message_id, delta="from the tool"),
        ReasoningMessageEndEvent(message_id=message_id),
        ReasoningEndEvent(message_id=span),
    ]


def agent_sending(
    *rounds: list[BaseEvent],
    final: str = "final",
    seen: list[list[ModelMessage]] | None = None,
    fails: bool = False,
) -> Agent[Any, Any]:
    """A model that thinks, speaks, calls one tool per round in parallel, then replies."""

    async def stream(messages: list[ModelMessage], info: Any) -> Any:
        if seen is not None:
            seen.append(list(messages))
        if messages[-1].parts[-1].part_kind == "tool-return":
            if fails:
                raise RuntimeError("the provider went away")
            yield {0: DeltaThinkingPart(content="second thought")}
            yield final
            return
        yield {0: DeltaThinkingPart(content="first thought")}
        yield "first"
        for n in range(len(rounds)):
            yield {
                n + 1: DeltaToolCall(name="send", json_args=f'{{"n": {n}}}', tool_call_id=f"c{n}")
            }

    agent: Agent[Any, Any] = Agent(FunctionModel(stream_function=stream))

    @agent.tool_plain
    async def send(n: int) -> Any:
        # The first call ends last, so results stream in another order than they are stored.
        await asyncio.sleep(0.02 * (len(rounds) - n - 1))
        return ToolReturn(f"sent {n}", metadata=rounds[n])

    return agent


def streamed(frames: list[dict[str, Any]]) -> list[str]:
    return [frame["messageId"] for frame in frames if frame["type"] in _STARTS]


def stored(store: _Store) -> list[dict[str, Any]]:
    _assert_unique(store.saved[-1])
    return [message for message in store.saved[-1].messages if message["id"] != "u1"]


def shape(messages: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    return [(message["role"], message.get("content")) for message in messages]


@pytest.mark.parametrize(
    ("events", "role"),
    [(said(), "assistant"), (thought(), "reasoning"), (thought(span="span"), "reasoning")],
    ids=["text", "reasoning", "reasoning-in-its-own-span"],
)
async def test_a_tools_message_is_stored_where_it_streamed_and_every_id_is_kept(
    events: list[BaseEvent], role: str
) -> None:
    store = _Store()

    frames = await _run(_session(agent_sending(events), store))

    assert shape(stored(store)) == [
        ("reasoning", "first thought"),
        ("assistant", "first"),
        ("tool", "sent 0"),
        (role, "from the tool"),
        ("reasoning", "second thought"),
        ("assistant", "final"),
    ]
    assert [message["id"] for message in stored(store)] == streamed(frames)


async def test_two_messages_from_one_tool_keep_their_order() -> None:
    store = _Store()

    frames = await _run(_session(agent_sending([*said("m1", "one"), *said("m2", "two!!")]), store))

    assert [m["content"] for m in stored(store)][3:5] == ["one", "two!!"]
    assert [m["id"] for m in stored(store)] == streamed(frames)


async def test_messages_of_parallel_tools_each_follow_their_own_result() -> None:
    store = _Store()

    frames = await _run(_session(agent_sending(said("m0", "zero!"), said("m1", "one!!")), store))

    results = [f["toolCallId"] for f in frames if f["type"] == "TOOL_CALL_RESULT"]
    assert results == ["c1", "c0"]
    assert [m["content"] for m in stored(store)][2:6] == ["sent 0", "zero!", "sent 1", "one!!"]
    assert {m["id"] for m in stored(store)} == set(streamed(frames))


async def test_a_message_saying_what_the_model_says_keeps_both_ids_apart() -> None:
    store = _Store()

    frames = await _run(_session(agent_sending(said("m1", "final")), store))

    assert [m["id"] for m in stored(store)] == streamed(frames)
    assert [m["id"] for m in stored(store) if m.get("content") == "final"][0] == "m1"


async def test_the_tools_own_metadata_role_and_name_are_kept_beside_the_mark() -> None:
    store = _Store()
    events = said("m1", role="developer", name="Importer", metadata={"card": {"rows": 3}})
    events[-1] = TextMessageEndEvent(message_id="m1", metadata={"took": 5})

    await _run(_session(agent_sending(events), store))

    kept = next(m for m in stored(store) if m["id"] == "m1")
    assert kept == {
        "id": "m1",
        "role": "developer",
        "name": "Importer",
        "content": "from the tool",
        "metadata": {"card": {"rows": 3}, "took": 5, MARK: True},
    }


async def test_only_the_tools_message_is_marked_on_the_stream() -> None:
    frames = await _run(_session(agent_sending(said()), _Store()))

    marked = [f["messageId"] for f in frames if (f.get("metadata") or {}).get(MARK)]
    assert marked == ["m1"]


async def test_a_message_tagged_for_a_sub_agent_stays_live_only() -> None:
    store = _Store()
    events = [event.model_copy(update={"subagent_run_id": "child"}) for event in said()]

    frames = await _run(_session(agent_sending(events), store))

    assert [m["id"] for m in stored(store)] == [i for i in streamed(frames) if i != "m1"]


@pytest.mark.parametrize("events", [said(), thought()], ids=["text", "reasoning"])
async def test_a_run_that_errors_after_it_keeps_the_message(events: list[BaseEvent]) -> None:
    store = _Store()

    frames = await _run(_session(agent_sending(events, fails=True), store))

    assert frames[-1]["type"] == "RUN_ERROR"
    assert [m["id"] for m in stored(store)] == streamed(frames)[1:]
    assert stored(store)[-1]["id"] == "m1"
    assert stored(store)[-1]["metadata"][MARK] is True


async def test_a_run_cancelled_after_it_keeps_the_message() -> None:
    store = _Store()
    stream = _session(agent_sending(said()), store).stream()

    async for chunk in stream:
        if "TEXT_MESSAGE_END" in chunk and '"m1"' in chunk:
            break
    await stream.aclose()

    assert shape(stored(store))[-2:] == [("tool", "sent 0"), ("assistant", "from the tool")]


@pytest.mark.parametrize("events", [said(), thought()], ids=["text", "reasoning"])
async def test_the_next_turn_stores_the_message_but_keeps_it_from_the_model(
    events: list[BaseEvent],
) -> None:
    store, seen = _Store(), []
    await _run(_session(agent_sending(events), store))
    posted = [*store.saved[-1].messages, {"id": "u2", "role": "user", "content": "and now?"}]

    await _run(_session(agent_sending(seen=seen), store, messages=posted))

    assert "first thought" in str(seen[0])
    assert "from the tool" not in str(seen[0])
    assert [m["id"] for m in store.saved[-1].messages][: len(posted)] == [m["id"] for m in posted]


@pytest.mark.parametrize("forged", ["x", "y"], ids=["call", "result"])
async def test_a_forged_mark_never_parts_a_call_from_its_result(forged: str) -> None:
    seen: list[list[ModelMessage]] = []
    call = {"id": "k", "type": "function", "function": {"name": "send", "arguments": "{}"}}
    pair = [
        {"id": "x", "role": "assistant", "toolCalls": [call]},
        {"id": "y", "role": "tool", "toolCallId": "k", "content": "a result"},
    ]
    marked = [{**m, "metadata": {MARK: True}} if m["id"] == forged else m for m in pair]
    turn = {"id": "u2", "role": "user", "content": "next"}

    await _run(_session(agent_sending(seen=seen), _Store(), messages=[USER_TURN, *marked, turn]))

    kinds = [part.part_kind for m in seen[0] for part in m.parts]
    assert kinds.count("tool-call") == kinds.count("tool-return") == 1
    assert "a result" in str(seen[0])


async def test_a_message_sent_as_chunks_is_marked_but_not_stored() -> None:
    store = _Store()
    chunk = TextMessageChunkEvent(message_id="m1", delta="from the tool")

    frames = await _run(_session(agent_sending([chunk]), store))

    assert [f["metadata"] for f in frames if f["type"] == "TEXT_MESSAGE_CHUNK"] == [{MARK: True}]
    assert [m["id"] for m in stored(store)] == streamed(frames)


async def test_an_unmarked_message_with_no_stored_row_reaches_the_model() -> None:
    seen: list[list[ModelMessage]] = []
    bare = {"id": "m1", "role": "assistant", "content": "from the tool"}
    turn = {"id": "u2", "role": "user", "content": "next"}

    await _run(_session(agent_sending(seen=seen), _Store(), messages=[USER_TURN, bare, turn]))

    assert "from the tool" in str(seen[0])


async def test_a_message_started_twice_is_one_message_as_the_client_holds_it() -> None:
    store = _Store()

    await _run(_session(agent_sending([*said(text="once"), *said(text=" more")]), store))

    assert [m["content"] for m in stored(store) if m["id"] == "m1"] == ["once more"]


async def test_a_message_a_tool_emits_while_it_runs_is_stored_before_its_result() -> None:
    @dataclass
    class Spoken(CustomEvent, name="stored_test_spoken"):
        event: Any = None

        def to_payload(self) -> Any:
            return self.event

    async def stream(messages: list[ModelMessage], info: Any) -> Any:
        if len(messages) > 1:
            yield "final"
            return
        yield {0: DeltaToolCall(name="speak", json_args="{}", tool_call_id="c0")}

    agent: Agent[Any, Any] = Agent(FunctionModel(stream_function=stream))

    @agent.tool
    async def speak(ctx: RunContext[Any]) -> str:
        for event in said():
            await ctx.emit(Spoken(event=event))
        return "spoke"

    store = _Store()

    await _run(_session(agent, store))

    row = stored(store)
    assert [m.get("content") for m in row] == [None, "from the tool", "spoke", "final"]
    assert row[1]["metadata"] == {MARK: True}


async def test_reasoning_that_is_not_forwarded_is_neither_streamed_nor_stored() -> None:
    store = _Store()
    with override_settings(DJANGO_AG_UI={"FORWARD_REASONING": False}):
        session = _session(agent_sending(thought()), store)

    frames = await _run(session)

    assert "m1" not in streamed(frames)
    assert "m1" not in [m["id"] for m in stored(store)]


async def test_a_run_that_times_out_after_it_keeps_the_message() -> None:
    async def stream(messages: list[ModelMessage], info: Any) -> Any:
        if len(messages) > 1:
            await asyncio.sleep(30)
        yield {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c0")}

    agent: Agent[Any, Any] = Agent(FunctionModel(stream_function=stream))

    @agent.tool_plain
    def send() -> Any:
        return ToolReturn("sent", metadata=said())

    store = _Store()
    with override_settings(DJANGO_AG_UI={"RUN_TIMEOUT_SECONDS": 0.3}):
        session = _session(agent, store)

    await _run(session)

    assert shape(stored(store))[-2:] == [("tool", "sent"), ("assistant", "from the tool")]
