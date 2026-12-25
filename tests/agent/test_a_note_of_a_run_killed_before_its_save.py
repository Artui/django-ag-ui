from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import Agent, CallToolsNode, FunctionToolset, RunContext
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    EnqueuedMessagesEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai_harness import step_persistence
from pydantic_ai_harness.compaction import SlidingWindowCompaction, SummarizingCompaction
from pydantic_ai_harness.step_persistence import StepPersistence
from pydantic_graph import End

from django_ag_ui.agent import agent_session
from django_ag_ui.agent.agent_session import _is_compacted
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.mark_enqueued import MarkEnqueued
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore, _summarizer
from tests.agent.test_agui_view import _drain, _post, _registry
from tests.agent.test_an_approval_of_a_call_that_asks_again import (
    _ASKED,
    _MOUNTS,
    _YES,
    _Confirms,
)
from tests.agent.test_kept_user_messages_are_stored_once import _PICKED
from tests.agent.test_resumed_history_through_the_view import (
    _PICK,
    _assert_no_id_twice,
    _body,
    _contents,
    _frames,
    _row,
    _user,
    _user_named,
)


def _copying(keep: int = 2) -> list[AbstractCapability[Any]]:
    """Summarizes before every request, and keeps each user message as a copy."""
    strategy = SummarizingCompaction(
        model=_summarizer(), keep_messages=keep, keep_user_messages=True
    )
    return [strategy, CompactionThreshold(tokens=60)]


def _sliding(keep: int = 3) -> list[AbstractCapability[Any]]:
    """Drops the oldest messages before every request; the note is among the last."""
    return [SlidingWindowCompaction(keep_messages=keep), CompactionThreshold(tokens=60)]


class _DyingStepStore(DefaultStepStore):
    """A step store whose worker goes away: what it saves once ``gone`` is lost."""

    gone = False

    async def save_snapshot(self, snapshot: Any) -> None:
        if not self.gone:
            await super().save_snapshot(snapshot)


class _Thread:
    """A thread whose tool enqueues notes, on a store that can lose a run's save."""

    def __init__(
        self,
        user: Any,
        capabilities: Sequence[AbstractCapability[Any]] = (),
        *,
        persists: bool = True,
    ) -> None:
        self.store = _KilledStore()
        self.seen: list[list[ModelMessage]] = []
        self._notes: list[Any] = []
        self.streamed: list[Any] = []
        self._called = 0
        self._breaks = self._picks = False
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=self._step_store if persists else None,
            conversation_store=self.store,
            get_user=lambda _request: user,
            capabilities=list(capabilities),
            toolsets=[FunctionToolset([self._look])],
        )

    def _step_store(self, request: Any) -> DefaultStepStore:
        self._steps = _DyingStepStore(request)
        return self._steps

    def _look(self, ctx: RunContext[Any]) -> str:
        self.called_with = ctx
        for note in self._notes.pop(0):
            # A run writes its id on the messages it is handed, so each run gets its own.
            ctx.enqueue(*deepcopy(note)) if isinstance(note, tuple) else ctx.enqueue(note)
        return "ok " * 200

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self._notes:
            self._called += 1
            calls = [("_look", f"c{self._called}"), *([("pick", "picked")] if self._picks else [])]
            yield {
                at: DeltaToolCall(name=name, json_args="{}", tool_call_id=call)
                for at, (name, call) in enumerate(calls)
            }
        elif self._breaks:
            self._steps.gone = True
            raise RuntimeError("the worker went away")
        else:
            yield f"Answer {len(self.seen)}."

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def turn(self, name: str, content: str | None = None, **options: Any) -> None:
        """Run the message ``name`` as run ``name``; ``notes`` has what each call enqueues."""
        self._notes = [list(notes) for notes in options.get("notes", [])]
        self.store.killed = options.get("killed", False)
        self._breaks = options.get("breaks", False)
        self._picks = options.get("picks", False)
        prompt = _user(name, content or name)
        if "metadata" in options:
            prompt["metadata"] = options["metadata"]
        body = _post(_body([options.get("posted", prompt)], run_id=name, tools=[_PICK]))
        source = options.get("source")
        answer = await self._view(body, **({"resume_from": source} if source else {}))
        frames = _frames(await _drain(answer))
        self.streamed += _notes([{**frame, "id": frame.get("messageId")} for frame in frames])
        self.store.killed = False


def _shape(row: Sequence[dict[str, Any]]) -> list[tuple[str, Any]]:
    """Each message's role and what it says, without the ids, which differ from run to run."""
    return [(message["role"], _told(message)) for message in row]


def _told(message: dict[str, Any]) -> Any:
    if message["role"] == "activity":
        entries = message["content"]["messages"]
        return message["activityType"], [(one["role"], one.get("content")) for one in entries]
    return message.get("content") or [call["id"] for call in message.get("toolCalls") or []]


async def _thread(name: str, capabilities: Any = list) -> _Thread:
    return _Thread(await _user_named(name), capabilities())


def _notes(row: Sequence[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """The id of each delivery ``row`` holds and what it holds, less the ids a dump makes up."""
    return [
        (m["id"], [_without_id(entry) for entry in m["content"]["messages"]])
        for m in row
        if m.get("activityType") == ENQUEUED_MESSAGES_ACTIVITY_TYPE
    ]


def _without_id(entry: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in entry.items() if key != "id"}


_LOOKED = (
    ModelResponse(parts=[ToolCallPart("look", {}, tool_call_id="h1")]),
    ModelRequest(parts=[ToolReturnPart("look", "found", "h1"), UserPromptPart("a note")]),
)
_ANSWER = (ModelResponse(parts=[TextPart("handed on")]), ModelRequest.user_text_prompt("go on"))
_TWO = (
    UserPromptPart("a note"),
    UserPromptPart("its end", timestamp=datetime(2026, 1, 1, tzinfo=UTC)),
)
_PROMPTS = [
    pytest.param([["a note"]], id="one"),
    pytest.param([["a note", "another"]], id="two-from-one-call"),
    pytest.param([["a note"], ["a note"]], id="the-same-from-two-calls"),
    pytest.param([[_TWO]], id="two-prompts"),
    pytest.param([[], ["a note"]], id="from-the-second-call"),
]


async def _saved_and_killed(capabilities: Any, notes: list[Any], **options: Any) -> list[_Thread]:
    """Two threads alike but for the second run of one, which is killed before its save."""
    threads = []
    for killed in (False, True):
        thread = await _thread(f"reader-{killed}", capabilities)
        await thread.turn("m1")
        await thread.turn("m2", source="m1", notes=notes, killed=killed, **options)
        await thread.turn("m3", source="m2")
        threads.append(thread)
    return threads


@pytest.mark.parametrize(
    "notes", [*_PROMPTS, pytest.param([["a note", _ANSWER]], id="an-answer-handed-on")]
)
@pytest.mark.django_db(transaction=True)
async def test_a_note_of_a_killed_run_is_stored_as_a_run_that_saved_itself_stores_it(
    notes: list[Any],
) -> None:
    saved, killed = await _saved_and_killed(list, notes)

    assert _contents(killed.row, "user") == ["m1", "m2", "m3"]
    assert _shape(killed.row) == _shape(saved.row)
    assert _notes(killed.row) == killed.streamed
    _assert_no_id_twice(killed.row)


@pytest.mark.parametrize("notes", _PROMPTS)
@pytest.mark.django_db(transaction=True)
async def test_a_note_a_compaction_copied_is_stored_as_the_activity_it_streamed(
    notes: list[Any],
) -> None:
    saved, killed = await _saved_and_killed(_copying, notes)

    assert _is_compacted(killed.seen[-1])
    assert _contents(killed.row, "user") == ["m1", "m2", "m3"]
    assert _notes(killed.row) == killed.streamed
    # The calls the summary replaced are in no snapshot, so the rest keeps its order without them.
    rest = iter(_shape(saved.row))
    assert all(said in rest for said in _shape(killed.row))
    _assert_no_id_twice(killed.row)


@pytest.mark.django_db(transaction=True)
async def test_an_answer_a_compaction_removed_is_left_out_of_the_activity() -> None:
    _, killed = await _saved_and_killed(_copying, [[_ANSWER]])

    ((enqueue_id, streamed),) = killed.streamed
    assert [entry["role"] for entry in streamed] == ["assistant", "user"]
    assert _notes(killed.row) == [(enqueue_id, streamed[1:])]


@pytest.mark.django_db(transaction=True)
async def test_a_note_a_compaction_left_in_place_is_stored_as_the_activity_it_streamed() -> None:
    saved, killed = await _saved_and_killed(_sliding, [["a note"]])

    assert _is_compacted(killed.seen[-1])
    assert _shape(killed.row) == _shape(saved.row)
    assert _notes(killed.row) == killed.streamed
    _assert_no_id_twice(killed.row)


@pytest.mark.django_db(transaction=True)
async def test_a_note_beside_an_unsaved_browser_call_is_stored_as_the_activity() -> None:
    rows = []
    for killed in (False, True):
        thread = await _thread(f"picker-{killed}")
        await thread.turn("m1")
        await thread.turn("m2", source="m1", notes=[["a note"]], picks=True, killed=killed)
        await thread.turn("m3", source="m2", posted=_PICKED)
        rows.append(thread.row)

    assert _shape(rows[1]) == _shape(rows[0])
    assert _notes(rows[1]) == thread.streamed
    assert len(thread.streamed) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_note_the_model_had_not_answered_is_in_neither_the_history_nor_the_thread() -> None:
    thread = await _thread("unanswered")
    await thread.turn("m1")
    await thread.turn("m2", source="m1", notes=[["a note"]], killed=True, breaks=True)

    await thread.turn("m3", source="m2")

    assert "a note" not in str(thread.seen[-1])
    assert [role for role, _ in _shape(thread.row)] == [
        *("user", "assistant"),
        *("user", "assistant", "tool"),
        *("user", "assistant"),
    ]


@pytest.mark.django_db(transaction=True)
async def test_a_note_of_a_thread_that_was_never_saved_is_stored_as_the_activity() -> None:
    thread = await _thread("unsaved")
    await thread.turn("m1", notes=[["a note"]], killed=True)

    await thread.turn("m2", source="m1")

    assert _contents(thread.row, "user") == ["m1", "m2"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 1


@pytest.mark.parametrize("capabilities", [list, _copying])
@pytest.mark.django_db(transaction=True)
async def test_a_typed_prompt_that_reads_like_the_note_is_stored_as_the_users(
    capabilities: Any,
) -> None:
    thread = await _thread("typist", capabilities)
    await thread.turn("m1")
    await thread.turn("m2", "a note", source="m1", notes=[["a note"]], killed=True)

    await thread.turn("m3", "a note", source="m2")

    typed = [(m["id"], m["content"]) for m in thread.row if m["role"] == "user"]
    assert typed == [("m1", "m1"), ("m2", "a note"), ("m3", "a note")]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 1


@pytest.mark.parametrize("capabilities", [list, _copying])
@pytest.mark.django_db(transaction=True)
async def test_a_note_is_stored_once_by_the_resumes_that_follow(capabilities: Any) -> None:
    thread = await _thread("follower", capabilities)
    await thread.turn("m1", notes=[["a note"]], killed=True)
    await thread.turn("m2", source="m1")
    before = thread.row

    await thread.turn("m3", source="m2", notes=[["a note"]])
    await thread.turn("m4", source="m3")

    assert thread.row[: len(before)] == before
    assert _contents(thread.row, "user") == ["m1", "m2", "m3", "m4"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 2


@pytest.mark.parametrize(
    "note", ["a note", _LOOKED, _TWO], ids=["text", "with-a-result", "two-prompts"]
)
@pytest.mark.parametrize("capabilities", [list, _copying], ids=["plain", "copying"])
@pytest.mark.django_db(transaction=True)
async def test_a_note_is_stored_after_each_run_since_was_killed(
    capabilities: Any, note: Any
) -> None:
    # The third run merges the copies a compaction left side by side, which drops their metadata.
    thread = await _thread("unlucky", capabilities)
    await thread.turn("m1", notes=[[note]], killed=True)
    await thread.turn("m2", "a note", source="m1", notes=[[]], killed=True)
    await thread.turn("m3", source="m2", notes=[[]], killed=True)

    await thread.turn("m4", source="m3")

    copies = capabilities is _copying
    assert _contents(thread.row, "user") == [*(() if copies else ("m1",)), "a note", "m3", "m4"]
    ((enqueue_id, entries),) = _notes(thread.row)
    ((streamed_id, streamed),) = thread.streamed
    assert enqueue_id == streamed_id
    assert entries == [entry for entry in streamed if entry["role"] == "user" or not copies]


@pytest.mark.parametrize("note", ["a note", _TWO], ids=["text", "two-prompts"])
@pytest.mark.django_db(transaction=True)
async def test_a_note_merged_with_the_answer_of_a_browser_call_is_stored_as_the_activity(
    note: Any,
) -> None:
    thread = await _thread("answerer")
    await thread.turn("m1", notes=[[note]], picks=True, killed=True)
    await thread.turn("m2", source="m1", posted=_PICKED, notes=[[]], killed=True)

    await thread.turn("m3", source="m2")

    assert _contents(thread.row, "user") == ["m1", "m3"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 1


class _Late(AbstractCapability[Any]):
    """Enqueues once, from the hook it is told to, as an inbox read there does."""

    def __init__(self, at: str, *notes: Any, **options: Any) -> None:
        self._at, self._options, self._left = at, options, list(notes or ["a note"])

    def _enqueue(self, ctx: RunContext[Any], at: str) -> None:
        while at == self._at and ctx.run_id == "m2" and self._left:
            ctx.enqueue(self._left.pop(0), **self._options)

    async def before_model_request(self, ctx: RunContext[Any], request_context: Any) -> Any:
        self._enqueue(ctx, "before the request")
        return request_context

    async def after_node_run(self, ctx: RunContext[Any], *, node: Any, result: Any) -> Any:
        if isinstance(result, End):
            self._enqueue(ctx, "at the end")
        elif isinstance(node, CallToolsNode):
            self._enqueue(ctx, "after the tools")
        return result


@pytest.mark.parametrize(
    "late",
    [
        pytest.param(lambda: _Late("before the request"), id="before-a-request"),
        pytest.param(lambda: _Late("at the end"), id="at-the-end"),
        pytest.param(lambda: _Late("before the request", priority="when_idle"), id="when-idle"),
    ],
)
@pytest.mark.parametrize("notes", [[], [[]]], ids=["no-call", "after-a-call"])
@pytest.mark.django_db(transaction=True)
async def test_a_note_a_capability_enqueued_is_stored_as_the_activity_it_streamed(
    late: Any, notes: list[Any]
) -> None:
    saved, killed = await _saved_and_killed(lambda: [late()], notes)

    assert _contents(killed.row, "user") == ["m1", "m2", "m3"]
    assert _shape(killed.row) == _shape(saved.row)
    assert _notes(killed.row) == killed.streamed
    assert len(killed.streamed) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_snapshot_without_the_mark_resumes_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _thread("earlier")
    await thread.turn("m1")
    with monkeypatch.context() as patched:
        patched.setattr(agent_session, "MarkEnqueued", lambda _history: AbstractCapability())
        await thread.turn("m2", source="m1", notes=[["a note"]], killed=True)

    await thread.turn("m3", source="m2")

    assert not any(Delivery.KEY in (m.metadata or {}) for m in thread.seen[-1])
    assert _contents(thread.row, "user") == ["m1", "m2", "a note", "m3"]
    assert _notes(thread.row) == []


@pytest.mark.django_db(transaction=True)
async def test_a_mark_a_client_posted_leaves_its_prompt_the_users() -> None:
    thread = await _thread("forger")
    metadata = {Delivery.KEY: {"theirs": None}}
    await thread.turn("m1", metadata=metadata, killed=True)

    await thread.turn("m2", source="m1")

    assert _contents(thread.row, "user") == ["m1", "m2"]
    assert _notes(thread.row) == []


@pytest.mark.django_db(transaction=True)
async def test_a_provider_is_not_sent_the_mark() -> None:
    thread = await _thread("provider")
    await thread.turn("m1", notes=[["a note"], []], killed=True)
    history = thread.seen[-1]
    assert any(Delivery.KEY in (m.metadata or {}) for m in history)
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.content.decode())
        return httpx.Response(500)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    provider = OpenAIProvider(api_key="k", http_client=client)
    with pytest.raises(ModelHTTPError):
        await Agent(OpenAIChatModel("gpt-4o", provider=provider)).run(message_history=history)

    assert "a note" in sent[0]
    assert Delivery.KEY not in sent[0]


@pytest.mark.django_db(transaction=True)
async def test_a_note_its_own_run_stored_is_not_added_by_a_resume_of_a_killed_one() -> None:
    thread = await _thread("stored", lambda: _sliding(2))
    await thread.turn("m1", notes=[[_ANSWER]])
    before = thread.row
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2")

    assert _is_compacted(thread.seen[-1])
    assert "handed on" in str(thread.seen[-1])
    assert thread.row[: len(before)] == before
    assert _notes(thread.row) == thread.streamed
    assert "handed on" not in _contents(thread.row, "assistant")


class _Meanwhile(AbstractCapability[Any]):
    """Enqueues with a tool's own context once its result is on the way to the model."""

    def __init__(self) -> None:
        self.thread: Any = None

    async def before_model_request(self, ctx: RunContext[Any], request_context: Any) -> Any:
        if ctx.run_id == "m2" and ctx.run_step == 2:
            self.thread.called_with.enqueue("a note")
        return request_context


@pytest.mark.django_db(transaction=True)
async def test_a_note_a_tool_enqueued_after_it_returned_is_stored_as_the_activity() -> None:
    late = _Meanwhile()
    thread = late.thread = await _thread("meanwhile", lambda: [late])
    await thread.turn("m1")
    await thread.turn("m2", source="m1", notes=[[]], killed=True)

    await thread.turn("m3", source="m2")

    assert _contents(thread.row, "user") == ["m1", "m2", "m3"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 1


def test_a_result_as_old_as_a_note_beside_it_is_not_the_notes() -> None:
    note = UserPromptPart("a note")
    result = ToolReturnPart("look", "ok", "c1", timestamp=note.timestamp)
    mark = {Delivery.KEY: {"e1": [note.timestamp.isoformat()]}}

    parted = enqueued_parts(ModelRequest(parts=[result, note], metadata=mark))

    assert parted == [(None, [result]), ("e1", [note])]


@pytest.mark.parametrize(
    ("notes", "late"),
    [
        pytest.param(["a note"], ["another"], id="a-tools-and-a-capabilitys"),
        pytest.param([], ["a note", "another"], id="two-from-a-capability"),
        pytest.param(["a note", _ANSWER], [], id="a-tools-beside-an-answer"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_note_compacted_in_the_step_that_delivers_it_is_stored_as_the_activity(
    notes: list[Any], late: list[str]
) -> None:
    capabilities = [*([_Late("after the tools", *late)] if late else []), *_copying()]
    thread = await _thread("copied-at-once", lambda: capabilities)
    await thread.turn("m1")
    await thread.turn("m2", source="m1", notes=[notes], killed=True)

    await thread.turn("m3", source="m2")

    assert _is_compacted(thread.seen[-1])
    assert _contents(thread.row, "user") == ["m1", "m2", "m3"]
    # The summary replaced the answer a tool handed on, so the activity holds the rest.
    assert _notes(thread.row) == [
        (enqueue_id, [entry for entry in entries if entry["role"] == "user"])
        for enqueue_id, entries in thread.streamed
    ]
    assert len(thread.streamed) == 2


@pytest.mark.django_db(transaction=True)
async def test_a_merged_note_keeps_its_tool_result_and_the_thread_posts_back() -> None:
    thread = await _thread("merged-result")
    await thread.turn("m1", notes=[[_LOOKED, "another"]], killed=True)
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2")

    assert _notes(thread.row) == thread.streamed
    assert [entry["role"] for entry in thread.streamed[0][1]] == ["assistant", "tool", "user"]
    again = _post(_body([*thread.row, _user("m4", "m4")], run_id="m4", tools=[_PICK]))
    answer = await thread._view(again)
    assert answer.status_code == 200
    await _drain(answer)


class _Told(_Confirms):
    """A call that asks again once approved, beside one whose tool enqueues a note."""

    def __init__(self, user: Any) -> None:
        killable = _KilledStore()
        toolsets = [FunctionToolset([self.confirm, self.tell])]
        super().__init__(user, toolsets=toolsets, conversation_store=killable, **_MOUNTS["both"])
        self.store = killable
        self.script = [[("confirm", {"target": "old"}, "c-1"), ("tell", {}, "c-2")]]
        self.streamed: list[Any] = []

    def tell(self, ctx: RunContext[Any]) -> str:
        ctx.enqueue("a note")
        return "told"

    async def turn(self, name: str, *messages: Any, killed: bool, **options: Any) -> None:
        self.store.killed = killed
        frames = await self.post(name, *messages, **options)
        self.streamed += _notes([{**frame, "id": frame.get("messageId")} for frame in frames])


@pytest.mark.parametrize(
    "killed",
    [pytest.param((True, True, False), id="from-the-first"), (False, True, True)],
)
@pytest.mark.django_db(transaction=True)
async def test_a_note_of_a_resume_that_paused_again_at_once_is_stored_as_the_activity(
    killed: tuple[bool, bool, bool],
) -> None:
    thread = _Told(await _user_named("paused-again"))
    await thread.turn("first", _ASKED, killed=killed[0])
    await thread.turn("second", answers=[_YES], source="first", killed=killed[1])
    await thread.turn("third", answers=[_YES], source="second", killed=killed[2])

    await thread.turn("fourth", _user("u4", "bye"), source="third", killed=False)

    assert thread.ran == ["old", "old"]
    row = list(thread.row)
    assert _contents(row, "user") == ["purge it", "bye"]
    assert _notes(row) == thread.streamed
    assert len(thread.streamed) == 1


class _Again(AbstractCapability[Any]):
    """Enqueues one part before each request of run ``m2``, as a message of its own."""

    def __init__(self, note: UserPromptPart) -> None:
        self._note = note

    async def before_model_request(self, ctx: RunContext[Any], request_context: Any) -> Any:
        if ctx.run_id == "m2":
            ctx.enqueue(self._note)
        return request_context


_NOTE = UserPromptPart("a note")


@pytest.mark.parametrize(
    ("notes", "capabilities"),
    [
        pytest.param([[_NOTE, _NOTE]], list, id="in-one-step"),
        pytest.param([[_NOTE, _NOTE]], _copying, id="in-one-step-copied"),
        pytest.param([[_NOTE], [_NOTE]], list, id="in-two-steps"),
        pytest.param([[]], lambda: [_Again(_NOTE)], id="as-two-messages"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_one_part_enqueued_twice_is_stored_as_both_activities(
    notes: list[Any], capabilities: Any
) -> None:
    thread = await _thread("twice", capabilities)
    await thread.turn("m1")
    # A tuple is copied before it is enqueued and a part is not, so both calls get the one object.
    await thread.turn("m2", source="m1", notes=notes, killed=True)

    await thread.turn("m3", source="m2")

    assert _contents(thread.row, "user") == ["m1", "m2", "m3"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 2


@pytest.mark.django_db(transaction=True)
async def test_an_answer_handed_on_takes_no_earlier_answer_into_its_activity() -> None:
    thread = await _thread("never-saved")
    await thread.turn("m1", killed=True)
    await thread.turn("m2", source="m1", notes=[[_ANSWER]], killed=True)

    await thread.turn("m3", source="m2")

    assert _notes(thread.row) == thread.streamed
    assert "Answer 1." in _contents(thread.row, "assistant")


def _called_again(call: str) -> tuple[ModelMessage, ...]:
    result = ToolReturnPart("_look", "noted", call)
    return (
        ModelResponse(parts=[ToolCallPart("_look", {}, tool_call_id=call)]),
        ModelRequest(parts=[result, UserPromptPart("a note")]),
    )


@pytest.mark.parametrize(
    "notes",
    [
        pytest.param([[_called_again("c1")]], id="the-same-step"),
        pytest.param([[], [_called_again("c1")]], id="an-earlier-step"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_note_that_reuses_a_call_id_leaves_the_runs_own_call_in_the_thread(
    notes: list[Any],
) -> None:
    saved, killed = await _saved_and_killed(list, notes)

    assert _shape(killed.row) == _shape(saved.row)
    assert [m["toolCallId"] for m in killed.row if m["role"] == "tool"][:1] == ["c1"]


async def test_a_delivery_held_whole_names_no_earlier_part_that_reads_like_it() -> None:
    typed = UserPromptPart("typed")
    prompt = ModelRequest(parts=[typed])
    delivered = ModelRequest(parts=[replace(typed)])
    event = EnqueuedMessagesEvent(enqueue_id="e1", messages=(delivered,))

    await MarkEnqueued().on_event(SimpleNamespace(messages=[prompt, delivered]), event=event)

    assert enqueued_parts(prompt) == [(None, [typed])]
    assert [name for name, _ in enqueued_parts(delivered)] == ["e1"]


async def test_two_copies_of_one_part_are_named_by_their_own_deliveries() -> None:
    note = UserPromptPart("a note")
    delivered = [ModelRequest(parts=[note]), ModelRequest(parts=[note])]
    # What a compaction of the delivering step leaves: a new message and part for each.
    history = [replace(message, parts=[replace(note)]) for message in delivered]
    capability = MarkEnqueued()

    for enqueue_id, message in zip(("e1", "e2"), delivered, strict=True):
        event = EnqueuedMessagesEvent(enqueue_id=enqueue_id, messages=(message,))
        await capability.on_event(SimpleNamespace(messages=history), event=event)

    assert [name for message in history for name, _ in enqueued_parts(message)] == ["e1", "e2"]


@dataclass
class _Frontier(StepPersistence):
    """Also snapshots each request before the model is called, as a host may set it to."""

    capture_frontier: bool = True


@pytest.mark.django_db(transaction=True)
async def test_a_merged_note_is_marked_before_the_request_that_sends_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(step_persistence, "StepPersistence", _Frontier)
    thread = await _thread("frontier")
    await thread.turn("m1", notes=[["a note"]], picks=True, killed=True)
    await thread.turn("m2", source="m1", posted=_PICKED, killed=True, breaks=True)

    await thread.turn("m3", source="m2")

    assert _contents(thread.row, "user") == ["m1", "m3"]
    assert _notes(thread.row) == thread.streamed
    assert len(thread.streamed) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_frontier_snapshot_holds_an_unanswered_note_before_it_is_marked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(step_persistence, "StepPersistence", _Frontier)
    thread = await _thread("frontier-unanswered")
    await thread.turn("m1")
    await thread.turn("m2", source="m1", notes=[["a note"]], killed=True, breaks=True)

    await thread.turn("m3", source="m2")

    assert _contents(thread.row, "user") == ["m1", "m2", "a note", "m3"]


@pytest.mark.django_db(transaction=True)
async def test_a_run_without_step_persistence_marks_nothing() -> None:
    thread = _Thread(await _user_named("unpersisted"), persists=False)

    await thread.turn("m1", notes=[["a note"]])

    assert len(thread.streamed) == 1
    assert not any(Delivery.KEY in (m.metadata or {}) for m in thread.seen[-1])
