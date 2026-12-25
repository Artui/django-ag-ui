from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import Agent, BinaryImage, FunctionToolset, RunContext, Tool
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import CompactionPart, ModelMessage, TextPart
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SlidingWindowCompaction, SummarizingCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore, _summarizer
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_files_a_model_makes import _DrawingModel, _kinds
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _frames,
    _row,
    _user,
    _user_named,
)

_Step = dict[str, Any]


def _sliding(keep: int) -> AbstractCapability[Any]:
    return SlidingWindowCompaction(keep_messages=keep)


def _summarizing(keep: int) -> AbstractCapability[Any]:
    return SummarizingCompaction(model=_summarizer(), keep_messages=keep)


def _keeping(keep: int) -> AbstractCapability[Any]:
    return SummarizingCompaction(model=_summarizer(), keep_messages=keep, keep_user_messages=True)


_STRATEGIES = pytest.mark.parametrize("strategy", [_sliding, _summarizing, _keeping])
_KEEPS = pytest.mark.parametrize("keep", [1, 2, 3])
_VISIBILITY = pytest.mark.parametrize("private", [True, False], ids=["private", "public"])


class _Scripted:
    """A thread whose model plays the steps of each turn, and compacts past a long result."""

    def __init__(
        self, user: Any, strategy: AbstractCapability[Any], *, private: bool, **options: Any
    ) -> None:
        self.store = _KilledStore()
        self.compacted = False
        self._steps: list[_Step] = []
        self._calls = 0
        visibility: dict[str, Any] = {"ui_visibility": "private"} if private else {}
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=DefaultStepStore,
            conversation_store=self.store,
            get_user=lambda _request: user,
            capabilities=[strategy, CompactionThreshold(tokens=100)],
            toolsets=[FunctionToolset([Tool(self._look, name="look", **visibility)])],
            **options,
        )

    def _look(self, ctx: RunContext[Any], note: str = "", idle: bool = False) -> str:
        if note:
            ctx.enqueue(note, priority="when_idle" if idle else "asap")
        return "ok " * 200

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.compacted |= any(isinstance(p, CompactionPart) for m in messages for p in m.parts)
        step = self._steps.pop(0)
        if thought := step.get("thinks"):
            yield {0: DeltaThinkingPart(content=thought)}
        if text := step.get("says"):
            yield text
        if (args := step.get("looks")) is not None:
            self._calls += 1
            call_id = f"c{self._calls}"
            yield {1: DeltaToolCall(name="look", json_args=json.dumps(args), tool_call_id=call_id)}

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def turn(self, name: str, *steps: _Step, source: str | None = None) -> None:
        self._steps = list(steps)
        body = _post(_body([_user(name, name)], run_id=name))
        answered = await self._view(body, **({"resume_from": source} if source else {}))
        assert "RUN_ERROR" not in [frame["type"] for frame in _frames(await _drain(answered))]


def _shown(row: list[dict[str, Any]]) -> list[str]:
    """Each message of ``row`` in short: who said what, a note, a call or its result."""
    out = []
    for message in row:
        if message["role"] == "activity":
            notes = [entry["content"] for entry in message["content"]["messages"]]
            out.append(f"note: {', '.join(notes)}")
        elif message["role"] == "tool":
            out.append(f"result {message['toolCallId']}")
        else:
            calls = [call["id"] for call in message.get("toolCalls") or ()]
            said = [text] if (text := message.get("content")) else []
            out.append(" ".join([f"{message['role']}:", *said, *calls]))
    return out


async def _ran(
    strategy: Callable[[int], AbstractCapability[Any]],
    keep: int,
    private: bool,
    *steps: _Step,
    **options: Any,
) -> _Scripted:
    """A thread of two turns and a third that ran ``steps``."""
    user = await _user_named(f"compactor-{keep}")
    thread = _Scripted(user, strategy(keep), private=private, **options)
    await thread.turn("first", {"says": "one"})
    await thread.turn("second", {"says": "two"}, source="first")
    before = thread.row
    await thread.turn("third", *steps, source="second")
    assert thread.compacted is (keep < 1000)
    assert thread.row[: len(before)] == before
    _assert_no_id_twice(thread.row)
    return thread


@_VISIBILITY
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_note_enqueued_before_a_compaction_is_stored_once_in_its_place(
    strategy: Any, keep: int, private: bool
) -> None:
    steps = [{"looks": {"note": "a note"}}, {"looks": {}}, {"looks": {}}, {"says": "done"}]

    thread = await _ran(strategy, keep, private, *steps)

    called = [] if private else ["assistant: c1", "result c1"]
    later = [] if private else ["assistant: c2", "result c2", "assistant: c3", "result c3"]
    assert _shown(thread.row[4:]) == [
        "user: third",
        *called,
        "note: a note",
        *later,
        "assistant: done",
    ]


_SCRIPTS = {
    "two-notes": [{"looks": {"note": "one"}}, {"looks": {"note": "two"}}, {"looks": {}}],
    "a-note-sent-twice": [{"looks": {"note": "one"}}, {"looks": {"note": "one"}}, {"looks": {}}],
    "text-and-reasoning": [
        {"thinks": "hm", "says": "let me look", "looks": {"note": "one"}},
        {"thinks": "hm again", "looks": {}},
        {"says": "once more", "looks": {}},
    ],
    "an-answer-a-note-follows": [
        {"looks": {"note": "one", "idle": True}},
        {"says": "interim"},
        {"looks": {}},
        {"looks": {}},
    ],
    "answers-that-read-the-same": [
        {"looks": {"note": "one", "idle": True}},
        {"says": "done"},
        {"looks": {"note": "two", "idle": True}},
        {"says": "done"},
        {"looks": {}},
    ],
}


@_VISIBILITY
@pytest.mark.parametrize("script", _SCRIPTS)
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_run_that_compacts_its_own_steps_stores_what_it_would_have_without(
    strategy: Any, keep: int, script: str, private: bool
) -> None:
    steps = [*_SCRIPTS[script], {"says": "done"}]
    whole = await _ran(_sliding, 1000, private, *steps)

    thread = await _ran(strategy, keep, private, *steps)

    assert _shown(thread.row) == _shown(whole.row)


@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_reasoning_the_browser_was_not_sent_is_stored_beside_its_turn(
    strategy: Any, keep: int
) -> None:
    steps = [
        {"thinks": "first", "says": "one more", "looks": {}},
        {"thinks": "second", "says": "let me look", "looks": {}},
        {"thinks": "third", "looks": {}},
        {"says": "done"},
    ]
    config = build_ag_ui_config(forward_reasoning=False)
    whole = await _ran(_sliding, 1000, False, *steps, config=config)

    thread = await _ran(strategy, keep, False, *steps, config=config)

    stored = _shown(thread.row)
    assert "reasoning: third" in stored
    assert stored == [message for message in _shown(whole.row) if message in stored]


@_VISIBILITY
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_the_run_adds_no_stored_note_again(
    strategy: Any, keep: int, private: bool
) -> None:
    steps = [{"looks": {"note": "one"}}, {"looks": {"note": "two"}}, {"looks": {}}]
    thread = await _ran(strategy, keep, private, *steps, {"says": "end"})
    before = thread.row

    await thread.turn("fourth", {"says": "four"}, source="third")

    assert thread.row[: len(before)] == before
    assert _shown(thread.row[len(before) :]) == ["user: fourth", "assistant: four"]


@_VISIBILITY
@pytest.mark.django_db(transaction=True)
async def test_a_note_of_a_run_that_was_never_saved_is_stored_as_a_note(private: bool) -> None:
    thread = _Scripted(await _user_named("killed"), _sliding(1000), private=private)
    await thread.turn("first", {"says": "one"})
    thread.store.killed = True
    steps = [{"looks": {"note": "a note"}}, {"says": "done"}]
    await thread.turn("second", *steps, source="first")
    thread.store.killed = False

    await thread.turn("third", {"says": "three"}, source="second")

    assert _shown(thread.row).count("note: a note") == 1
    assert "user: a note" not in _shown(thread.row)


@_KEEPS
@pytest.mark.django_db(transaction=True)
async def test_a_shortened_copy_of_a_note_is_not_stored_beside_it(keep: int) -> None:
    def shortening(keep: int) -> AbstractCapability[Any]:
        return replace(_keeping(keep), keep_user_messages_max_chars=60)

    note = "a long note " * 10
    steps = [{"looks": {"note": note}}, {"looks": {}}, {"looks": {}}, {"says": "done"}]

    thread = await _ran(shortening, keep, True, *steps)

    assert _shown(thread.row[4:]) == ["user: third", f"note: {note}", "assistant: done"]


@pytest.mark.django_db(transaction=True)
async def test_a_file_a_compacted_run_made_is_stored_once() -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    capabilities = [SlidingWindowCompaction(keep_messages=1), CompactionThreshold(tokens=1)]
    view = DjangoAGUIView(
        _registry(),
        agent_factory=lambda _registry, _config: Agent(
            model, output_type=[str, BinaryImage], capabilities=capabilities
        ),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=_returning(await _user_named("drawer")),
        config=build_ag_ui_config(preserve_file_data=True),
    )
    await _drain(await view(_post(_body([_user("u1", "draw")], run_id="r1"))))
    before = _row(store)

    await _drain(await view(_post(_body([_user("u2", "again")], run_id="r2")), resume_from="r1"))

    assert any(isinstance(p, CompactionPart) for m in model.seen[-1] for p in m.parts)
    made = _row(store)[len(before) :]
    assert _row(store)[: len(before)] == before
    assert _kinds(made) == ["user", *_kinds(before)[1:]]
    _assert_no_id_twice(_row(store))


def _returning(user: Any) -> Callable[[Any], Any]:
    return lambda _request: user


class _Rewording(AbstractCapability[Any]):
    """A host's capability that rewords an answer once the model has given it."""

    async def after_model_request(self, _ctx: Any, *, response: Any, **_options: Any) -> Any:
        return replace(response, parts=[TextPart("The code is hidden.")])


@pytest.mark.django_db(transaction=True)
async def test_a_run_that_did_not_compact_stores_only_what_its_history_says() -> None:
    thread = _Scripted(await _user_named("host"), _Rewording(), private=True)

    await thread.turn("first", {"says": "The code is 1234."})

    assert not thread.compacted
    assert [message["content"] for message in thread.row] == ["first", "The code is hidden."]
