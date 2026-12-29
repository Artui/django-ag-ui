from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic_ai import Agent, BinaryContent, FunctionToolset, RunContext
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_a_note_of_a_failed_run_before_a_killed_one import _stored
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _notes
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _summarizing,
    _Thread,
    _thread,
)
from tests.agent.test_agent_session import _cut_at, _RecordingStore, _session
from tests.agent.test_agui_view import _registry
from tests.agent.test_resumed_history_through_the_view import _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_MOUNTS = pytest.mark.parametrize(
    "mount", [{}, {"run_store": None}], ids=["run-store", "steps-alone"]
)
_FAILED = ["m1: m1", "Answer 1.", "m2: m2", "call c1", "result c1", "note: a note"]


class _Scripted(_Thread):
    """A thread whose model says and calls what ``script`` lists, and then fails."""

    def __init__(self, user: Any, note: Any, script: list[Any], **enqueued: Any) -> None:
        super().__init__(user, _sliding())
        self._note, self._script, self._enqueued = note, script, enqueued
        options = {**self.options, "capabilities": [], "toolsets": [FunctionToolset([self._add])]}
        self._view = DjangoAGUIView(_registry(), **options, get_user=lambda _request: user)

    def _add(self, ctx: RunContext[Any]) -> str:
        note, self._note = self._note, ()
        if note:
            ctx.enqueue(*note, **self._enqueued)
        return "ok"

    async def _stream(self, messages: Any, info: Any) -> Any:
        if not self._script:
            raise RuntimeError("provider down")
        yield self._script.pop(0)


def _call(name: str) -> dict[int, DeltaToolCall]:
    return {0: DeltaToolCall("_add", "{}", tool_call_id=name)}


@_MOUNTS
@pytest.mark.parametrize("strategy", [None, _sliding, _summarizing, _copying])
async def test_the_note_is_stored_once_in_its_place_and_stays_so_after_a_resume(
    strategy: Any, mount: dict[str, Any]
) -> None:
    options = {**mount, **({} if strategy else {"capabilities": []})}
    thread = await _thread("noted", (strategy or _sliding)(), **options)
    await thread.turn("m1", notes=[])

    await thread.turn("m2", source="m1", notes=[["a note"]], fails=True)

    assert _stored(thread) == _FAILED
    note = thread.row[-1]
    await thread.turn("m3", source="m2", notes=[])
    turns = ["m3: m3", "Answer 4."]
    assert _stored(thread) == [*_FAILED, *turns]
    assert note in thread.row
    await thread.turn("m4", source="m3", notes=[])
    assert _stored(thread) == [*_FAILED, *turns, "m4: m4", "Answer 5."]


@_MOUNTS
async def test_each_note_is_stored_where_the_failed_run_was_sent_it(mount: dict[str, Any]) -> None:
    thread = await _thread("noted-twice", _sliding(), **mount)

    await thread.turn("m1", notes=[["a note"], ["another"]], fails=True)

    first, second = ["call c1", "result c1", "note: a note"], ["call c2", "result c2"]
    assert _stored(thread) == ["m1: m1", *first, *second, "note: another"]


async def test_a_note_between_a_text_and_a_later_call_leaves_the_call_beside_its_result() -> None:
    script = [_call("c1"), "Wait.", _call("c2")]
    user = await _user_named("idler")
    thread = _Scripted(user, ("a note",), script, priority="when_idle")

    await thread.turn("m1")

    said = ["call c1", "result c1", "Wait.", "note: a note", "call c2", "result c2"]
    assert _stored(thread) == ["m1: m1", *said]
    assert all(message["id"] for message in thread.row)


@pytest.mark.parametrize("text", [(), ("a chart",)], ids=["alone", "with-text"])
async def test_a_file_enqueued_as_bytes_is_left_out_of_the_note(text: tuple[str, ...]) -> None:
    image = BinaryContent(data=b"\x89PNG", media_type="image/png")
    thread = _Scripted(await _user_named("painter"), (*text, image), [_call("c1")])

    await thread.turn("m1")

    notes = [m for m in thread.row if m["role"] == "activity"]
    parts = [part for m in notes for one in m["content"]["messages"] for part in one["content"]]
    assert [part["text"] for part in parts] == [*text]
    assert len(notes) == len(text)


async def test_a_cancelled_run_keeps_the_note_too() -> None:
    async def stream(messages: list[Any], _info: Any) -> Any:
        if len(messages) == 1:
            yield _call("c1")
            return
        yield "Reading it."
        await asyncio.Event().wait()

    agent: Agent[Any, Any] = Agent(FunctionModel(stream_function=stream))

    @agent.tool
    async def _add(ctx: RunContext[Any]) -> str:
        ctx.enqueue("a note")
        return "ok"

    store = _RecordingStore()
    await _cut_at(_session(agent, conversation_store=store), lambda chunk: "Reading" in chunk)

    _, conversation = store.saved
    roles = ["user", "assistant", "tool", "activity", "assistant"]
    assert [message["role"] for message in conversation.messages] == roles
    note = {"role": "user", "content": "a note"}
    assert [said for _, said in _notes(conversation.messages)] == [[note]]


async def test_a_note_that_a_host_took_out_stays_out_where_the_next_run_was_killed() -> None:
    thread = await _thread("host", _summarizing())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[["a note"], []], fails=True)
    await thread.turn("m3", source="m2", notes=[], killed=True)
    stored = thread.store.rows["t1"]
    assert len(_notes(stored.messages)) == 1
    stored.messages[:] = [
        message
        for message in stored.messages
        if message.get("activityType") != ENQUEUED_MESSAGES_ACTIVITY_TYPE
    ]

    await thread.turn("m4", source="m3", notes=[])

    turns = ["call c2", "result c2", "m3: m3", "Answer 5.", "m4: m4", "Answer 6."]
    assert _stored(thread) == [*_FAILED[:-1], *turns]
