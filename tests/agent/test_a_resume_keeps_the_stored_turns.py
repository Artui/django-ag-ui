from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic_ai import FunctionToolset, Tool
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import (
    CompactOnRequest,
    SlidingWindowCompaction,
    SummarizingCompaction,
)

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.is_start_save import is_start_save
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _contents,
    _frames,
    _prompts,
    _row,
    _user,
    _user_named,
)

_Capabilities = Callable[[], list[AbstractCapability[Any]]]


class _KilledStore(_ThreadStore):
    """A store that writes nothing while ``killed``, as when the worker dies before the save."""

    killed = False

    async def save(self, conversation: Conversation, *, request: Any) -> None:
        if not self.killed or is_start_save(conversation):
            await super().save(conversation, request=request)


def _summarizer() -> FunctionModel:
    return FunctionModel(lambda _messages, _info: ModelResponse(parts=[TextPart("SUMMARY")]))


def _summarizing() -> list[AbstractCapability[Any]]:
    return [SummarizingCompaction(model=_summarizer(), keep_messages=2), CompactOnRequest()]


def _sliding() -> list[AbstractCapability[Any]]:
    return [SlidingWindowCompaction(keep_messages=2), CompactOnRequest()]


def _summarizing_first() -> list[AbstractCapability[Any]]:
    strategy = SummarizingCompaction(model=_summarizer(), keep_messages=1)
    return [strategy, CompactionThreshold(tokens=30)]


def _sliding_first() -> list[AbstractCapability[Any]]:
    return [SlidingWindowCompaction(keep_messages=1), CompactionThreshold(tokens=30)]


# The first two compact between the third run's steps, the others before its first request.
_STRATEGIES = pytest.mark.parametrize(
    "capabilities", [_summarizing, _sliding, _summarizing_first, _sliding_first]
)
_BETWEEN_STEPS = pytest.mark.parametrize("capabilities", [_summarizing, _sliding])


def _peek() -> str:
    """Look, which the client is never told."""
    return "ok " * 200


class _Thread:
    """A thread whose every answer is ``done``, and whose ``third`` turn asks for a compaction."""

    def __init__(self, user: Any, capabilities: list[AbstractCapability[Any]]) -> None:
        self.store = _KilledStore()
        self.seen: list[list[ModelMessage]] = []
        self.peeks: int | None = None
        self.thinks = False
        self._asks = any(isinstance(c, CompactOnRequest) for c in capabilities)
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=DefaultStepStore,
            conversation_store=self.store,
            get_user=lambda _request: user,
            capabilities=capabilities,
            toolsets=[FunctionToolset([Tool(_peek, ui_visibility="private")])],
        )

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self.peeks is not None:
            if not self.peeks:
                raise RuntimeError("the provider failed")
            if self.thinks:
                yield {0: DeltaThinkingPart(content=f"hm {self.peeks}")}
            yield {1: DeltaToolCall(name="_peek", json_args="{}", tool_call_id=f"p{self.peeks}")}
            self.peeks -= 1
            return
        returned = any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
        if self._asks and _prompts(messages)[-1:] == ["third"] and not returned:
            yield {0: DeltaToolCall(name="compact_context", json_args="{}", tool_call_id="c")}
        elif _prompts(messages)[-1:] == ["peek"] and not returned:
            yield {0: DeltaToolCall(name="_peek", json_args="{}", tool_call_id="p")}
        elif returned and not self._asks:
            yield f"peeked {len(self.seen)}"
        else:
            yield "done"

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def turn(self, prompt: str, **options: Any) -> None:
        """Run ``prompt`` as run and message ``prompt``, or as message ``message_id``."""
        thread_id = options.get("thread_id", "t1")
        posted = [
            *options.get("before", []),
            _user(options.get("message_id", prompt), prompt),
        ]
        run_id = options.get("run_id", prompt)
        self.store.killed = options.get("killed", False)
        source = options.get("source")
        self.peeks, self.thinks = options.get("fails_after"), options.get("thinks", False)
        fails = self.peeks is not None
        body = _post(_body(posted, run_id=run_id, thread_id=thread_id))
        answered = await self._view(body, **({"resume_from": source} if source else {}))
        frames = _frames(await _drain(answered))
        self.store.killed, self.peeks = False, None
        assert any(frame["type"] == "RUN_ERROR" for frame in frames) is fails


def _compacted(messages: list[ModelMessage]) -> bool:
    return any(isinstance(part, CompactionPart) for m in messages for part in m.parts)


async def _two_turns(capabilities: _Capabilities) -> _Thread:
    thread = _Thread(await _user_named("resumer"), capabilities())
    await thread.turn("first")
    await thread.turn("second", source="first")
    return thread


def _said(row: list[dict[str, Any]]) -> list[str]:
    """Each message of ``row`` in short: a prompt's or an answer's text, a call or a result."""
    return [
        "call" if m.get("toolCalls") else "result" if m["role"] == "tool" else m["content"]
        for m in row
    ]


def _assert_no_summary(row: list[dict[str, Any]]) -> None:
    assert [m for m in row if m["role"] == "activity"] == []
    assert "SUMMARY" not in json.dumps(row)
    assert "left out" not in json.dumps(row)


@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_a_compacting_run_that_was_never_saved_keeps_the_stored_turns(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    before = thread.row
    await thread.turn("third", source="second", killed=True)
    assert thread.row == [*before, _user("third", "third")]
    thread.seen.clear()

    await thread.turn("new", source="third")

    assert _compacted(thread.seen[0])
    after = thread.row
    assert after[: len(before)] == before
    asks = capabilities in (_summarizing, _sliding)
    steps = ["call", "result", "done"] if asks else ["done"]
    assert _said(after[len(before) :]) == ["third", *steps, "new", "done"]
    _assert_no_id_twice(after)
    _assert_no_summary(after)
    thread.seen.clear()

    await thread.turn("next", before=after)

    if asks:  # The others compact this turn again first.
        assert _prompts(thread.seen[0]) == ["first", "second", "third", "new", "next"]
    assert _contents(thread.row, "user")[:3] == ["first", "second", "third"]


@_BETWEEN_STEPS
@pytest.mark.django_db(transaction=True)
async def test_a_second_resume_keeps_the_stored_turns_too(capabilities: _Capabilities) -> None:
    thread = await _two_turns(capabilities)
    before = thread.row
    await thread.turn("third", source="second", killed=True)
    await thread.turn("new", source="third", killed=True)
    third = ["third", "call", "result", "done"]
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == [*third, "new"]

    await thread.turn("newer", source="new")

    after = thread.row
    assert after[: len(before)] == before
    assert _said(after[len(before) :]) == [*third, "new", "done", "newer", "done"]
    _assert_no_id_twice(after)
    _assert_no_summary(after)


@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_retry_of_the_unsaved_prompt_keeps_the_stored_turns(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    before = thread.row
    await thread.turn("third", source="second", killed=True)

    await thread.turn("third", source="third", run_id="retried")

    after = thread.row
    assert after[: len(before)] == before
    assert _contents(after, "user") == ["first", "second", "third"]
    _assert_no_id_twice(after)


@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_fork_of_a_compacting_run_that_was_never_saved_copies_the_stored_turns(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    await thread.turn("third", source="second", killed=True)
    before = thread.row

    await thread.turn("new", source="third", thread_id="t2")

    forked = _row(thread.store, "t2")
    assert forked[: len(before)] == before
    assert _contents(forked, "user") == ["first", "second", "third", "new"]
    assert _said(forked)[-2:] == ["new", "done"]
    _assert_no_id_twice(forked)
    _assert_no_summary(forked)
    assert thread.row == before


@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_a_saved_compacting_run_still_drops_the_turn_after_it(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    await thread.turn("third", source="second")
    saved = thread.row
    await thread.turn("fourth", source="third")
    thread.seen.clear()

    await thread.turn("new", source="third")

    assert _compacted(thread.seen[0])
    assert thread.row[:-2] == saved
    assert _said(thread.row[-2:]) == ["new", "done"]


@pytest.mark.django_db(transaction=True)
async def test_a_saved_run_that_called_a_private_tool_is_not_stored_twice() -> None:
    def summarizing() -> list[AbstractCapability[Any]]:
        strategy = SummarizingCompaction(model=_summarizer(), keep_messages=2)
        return [strategy, CompactionThreshold(tokens=100)]

    thread = await _two_turns(summarizing)
    await thread.turn("peek", source="second")
    assert _compacted(thread.seen[-1])
    assert "peek" not in _prompts(thread.seen[-1])
    saved = thread.row
    await thread.turn("fourth", source="peek")
    assert thread.row[: len(saved)] == saved
    assert _said(thread.row[len(saved) :])[0] == "fourth"

    await thread.turn("new", source="peek")

    assert thread.row[: len(saved)] == saved
    assert _said(thread.row[len(saved) :]) == ["new", "peeked 6"]


@pytest.mark.parametrize("killed", [True, False])
@pytest.mark.parametrize("thinks", [True, False])
@pytest.mark.parametrize("strategy", [SummarizingCompaction, SlidingWindowCompaction])
@pytest.mark.django_db(transaction=True)
async def test_a_run_that_failed_with_only_private_calls_left_keeps_the_stored_turns(
    strategy: Any, thinks: bool, killed: bool
) -> None:
    def compacting() -> list[AbstractCapability[Any]]:
        model = {"model": _summarizer()} if strategy is SummarizingCompaction else {}
        return [strategy(keep_messages=2, **model), CompactionThreshold(tokens=100)]

    thread = await _two_turns(compacting)
    await thread.turn("peek", source="second", fails_after=3, thinks=thinks, killed=killed)
    assert _compacted(thread.seen[-1])
    assert "peek" not in _prompts(thread.seen[-1])
    before = thread.row
    assert _contents(before, "user") == ["first", "second", "peek"]

    await thread.turn("new", source="peek")

    # A saved run that failed loses its thoughts at the next run; a killed one keeps them.
    kept = before if killed else [turn for turn in before if turn["role"] != "reasoning"]
    assert thread.row[: len(kept)] == kept
    assert _contents(thread.row, "user")[-1] == "new"
    _assert_no_id_twice(thread.row)
    _assert_no_summary(thread.row)
    thoughts = _contents(thread.row, "reasoning")
    assert len(thoughts) == len(set(thoughts))
    assert bool(thoughts) is (thinks and killed)


# --- Another branch's turn, which goes after a compaction too ---


@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_turn_saved_after_the_unsaved_run_goes_when_that_one_is_resumed(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    before = thread.row
    await thread.turn("third", source="second", killed=True)
    await thread.turn("fourth", source="second")
    assert _said(thread.row[len(before) :]) == ["fourth", "done"]

    await thread.turn("new", source="third")

    assert thread.row[: len(before)] == before
    asks = capabilities in (_summarizing, _sliding)
    steps = ["call", "result", "done"] if asks else ["third", "done"]
    assert _said(thread.row[len(before) :]) == [*steps, "new", "done"]
    _assert_no_id_twice(thread.row)


@_BETWEEN_STEPS
@pytest.mark.django_db(transaction=True)
async def test_a_turn_saved_after_an_unsaved_resume_of_a_compacted_run_goes_with_its_resume(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    await thread.turn("third", source="second")
    before = thread.row
    await thread.turn("fourth", source="third", killed=True)
    await thread.turn("fifth", source="third")
    assert _said(thread.row[len(before) :]) == ["fifth", "done"]

    await thread.turn("new", source="fourth")

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["fourth", "done", "new", "done"]
    _assert_no_id_twice(thread.row)


@_BETWEEN_STEPS
@pytest.mark.django_db(transaction=True)
async def test_a_turn_that_cut_the_compacted_run_from_the_row_goes_when_that_one_is_resumed(
    capabilities: _Capabilities,
) -> None:
    thread = await _two_turns(capabilities)
    before = thread.row
    await thread.turn("third", source="second")
    await thread.turn("fourth", source="second")
    assert _said(thread.row[len(before) :]) == ["fourth", "done"]

    await thread.turn("new", source="third")

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["call", "result", "done", "new", "done"]
    _assert_no_id_twice(thread.row)


@pytest.mark.parametrize(("capabilities", "read"), [(_summarizing, []), (_sliding, ["first"])])
@pytest.mark.django_db(transaction=True)
async def test_another_conversations_row_is_replaced_by_what_the_resumed_run_read(
    capabilities: _Capabilities, read: list[str]
) -> None:
    thread = await _two_turns(capabilities)
    await thread.turn("third", source="second", killed=True)
    thread.store.rows.clear()
    await thread.turn("something else")
    assert _said(thread.row) == ["something else", "done"]

    await thread.turn("new", source="third")

    assert _said(thread.row) == [*read, "call", "result", "done", "new", "done"]
    _assert_no_id_twice(thread.row)


# --- A mismatch no compaction caused ---


@pytest.mark.django_db(transaction=True)
async def test_without_a_compaction_a_turn_after_the_unsaved_run_is_replaced() -> None:
    thread = await _two_turns(list)
    before = thread.row
    await thread.turn("third", source="second", killed=True)
    await thread.turn("fourth", source="second")

    await thread.turn("new", source="third")

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["third", "done", "new", "done"]


@pytest.mark.parametrize(
    ("capabilities", "steps"),
    [
        (list, ["done"]),
        (_summarizing, ["call", "result", "done"]),
        (_sliding, ["call", "result", "done"]),
    ],
    ids=["uncompacted", "summarized", "slid"],
)
@pytest.mark.django_db(transaction=True)
async def test_an_unsaved_branch_drops_the_later_turns_as_it_begins(
    capabilities: _Capabilities, steps: list[str]
) -> None:
    thread = await _two_turns(capabilities)
    await thread.turn("third", source="first", killed=True)
    assert _said(thread.row) == ["first", "done", "third"]

    await thread.turn("new", source="third")

    assert _said(thread.row) == ["first", "done", "third", *steps, "new", "done"]


@pytest.mark.django_db(transaction=True)
async def test_without_a_compaction_another_conversations_row_is_replaced() -> None:
    thread = await _two_turns(list)
    thread.store.rows["t1"].messages[:] = [_user("other", "something else")]

    await thread.turn("new", source="second")

    assert _said(thread.row) == ["first", "done", "second", "done", "new", "done"]
