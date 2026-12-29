from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import FunctionToolset, RunContext, Tool
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SlidingWindowCompaction, SummarizingCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore, _summarizer
from tests.agent.test_agui_view import _drain, _post, _registry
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
from tests.agent.without_thread_copies import LOGS, without_thread_copies


def _sliding(keep: int) -> AbstractCapability[Any]:
    return SlidingWindowCompaction(keep_messages=keep)


def _summarizing(keep: int) -> AbstractCapability[Any]:
    return SummarizingCompaction(model=_summarizer(), keep_messages=keep)


def _keeping(keep: int) -> AbstractCapability[Any]:
    return SummarizingCompaction(model=_summarizer(), keep_messages=keep, keep_user_messages=True)


_STRATEGIES = pytest.mark.parametrize("strategy", [_sliding, _summarizing, _keeping])
_LOSING = pytest.mark.parametrize("strategy", [_sliding, _summarizing])
_KEEPS = pytest.mark.parametrize("keep", [1, 2, 3])
_LOGS = pytest.mark.parametrize("logs", [lambda: None, DefaultRunStore], ids=["steps", "log"])
_KILLED = pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])


class _Thread:
    """A thread whose runs compact before each request, with a private tool that returns much."""

    def __init__(self, user: Any, strategy: AbstractCapability[Any], **options: Any) -> None:
        self.store = _KilledStore()
        self.seen: list[list[ModelMessage]] = []
        self._calls = self._called = 0
        self._note: str | None = None
        self._answer = ""
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=DefaultStepStore,
            conversation_store=self.store,
            get_user=lambda _request: user,
            capabilities=[strategy, CompactionThreshold(tokens=60)],
            toolsets=[FunctionToolset([Tool(self._look, name="look", ui_visibility="private")])],
            **options,
        )

    def _look(self, ctx: RunContext[Any]) -> str:
        if self._note is not None:
            ctx.enqueue(self._note)
            self._note = None
        return "ok " * 200

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self._calls:
            self._calls -= 1
            self._called += 1
            yield {0: DeltaToolCall(name="look", json_args="{}", tool_call_id=f"c{self._called}")}
        else:
            yield self._answer

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def turn(self, name: str, content: Any = None, **options: Any) -> None:
        """Run the message ``name`` as run ``name``, answered "Done." unless told otherwise."""
        self._calls, self._note = options.get("calls", 0), options.get("note")
        self._answer = options.get("answer", "Done.")
        self.store.killed = options.get("killed", False)
        prompt = {**_user(name, ""), "content": content or name}
        body = _post(
            _body([*options.get("before", []), prompt], run_id=options.get("run_id", name))
        )
        source = options.get("source")
        answered = await self._view(body, **({"resume_from": source} if source else {}))
        frames = _frames(await _drain(answered))
        self.store.killed = False
        assert not [frame for frame in frames if frame["type"] == "RUN_ERROR"]


async def _thread(strategy: AbstractCapability[Any], **options: Any) -> _Thread:
    return _Thread(await _user_named("resumer"), strategy, **options)


def _prompt_ids(row: Sequence[dict[str, Any]]) -> list[str]:
    return [message["id"] for message in row if message["role"] == "user"]


# --- Every stored message stays ---


@pytest.mark.parametrize("note", [None, "a note"], ids=["plain", "note"])
@pytest.mark.parametrize("calls", [1, 3])
@_KILLED
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_after_two_answers_that_read_the_same_keeps_every_stored_message(
    strategy: Any, keep: int, killed: bool, calls: int, note: str | None
) -> None:
    thread = await _thread(strategy(keep))
    await thread.turn("m1")
    await thread.turn("m2", source="m1")
    if killed:
        await thread.turn("unsaved", source="m2", killed=True)
    await thread.turn("m3", source="unsaved" if killed else "m2", calls=calls, note=note)
    before = thread.row
    assert _contents(before, "assistant")[-2:] == ["Done.", "Done."]

    await thread.turn("m4", source="m3")

    after = thread.row
    assert after[: len(before)] == before
    assert _prompt_ids(after[len(before) :]) == ["m4"]
    assert _contents(after[len(before) :], "assistant") == ["Done."]
    _assert_no_id_twice(after)


@_KILLED
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_after_two_prompts_that_read_the_same_keeps_every_stored_message(
    strategy: Any, keep: int, killed: bool
) -> None:
    thread = await _thread(strategy(keep))
    await thread.turn("m1", "go on")
    await thread.turn("m2", "go on", source="m1")
    if killed:
        await thread.turn("unsaved", "go on", source="m2", killed=True)
    await thread.turn("m3", "go on", source="unsaved" if killed else "m2", calls=2)
    before = thread.row

    await thread.turn("m4", "go on", source="m3")

    after = thread.row
    assert after[: len(before)] == before
    assert _prompt_ids(after[len(before) :]) == ["m4"]
    _assert_no_id_twice(after)


@_LOSING
@pytest.mark.django_db(transaction=True)
async def test_an_answer_two_stored_turns_gave_keeps_the_turns_after_them(strategy: Any) -> None:
    # The run that was never saved left nothing but an answer that m2 and m3 gave too.
    thread = await _thread(strategy(1))
    for name, source, answer in (
        ("m1", None, "Hello."),
        ("m2", "m1", "Done."),
        ("m3", "m2", "Done."),
        ("m4", "m3", "It is blue."),
    ):
        await thread.turn(name, source=source, answer=answer)
    before = thread.row
    await thread.turn("unsaved", source="m4", calls=2, killed=True)

    await thread.turn("m5", source="unsaved")

    assert "unsaved" not in _prompts(thread.seen[-1])
    assert thread.row[: len(before)] == before
    assert _prompt_ids(thread.row)[-1] == "m5"


@pytest.mark.django_db(transaction=True)
async def test_an_answer_the_first_turn_gave_is_not_the_one_of_a_later_run() -> None:
    # A sliding window keeps the first prompt, so the history says whose the first turn is.
    thread = await _thread(_sliding(1))
    await thread.turn("m1")
    await thread.turn("m2", source="m1", answer="It is blue.")
    before = thread.row
    await thread.turn("unsaved", source="m2", calls=2, killed=True)

    await thread.turn("m3", source="unsaved")

    assert _prompts(thread.seen[-1])[0] == "m1"
    assert "unsaved" not in _prompts(thread.seen[-1])
    assert thread.row[: len(before)] == before
    assert _contents(thread.row[len(before) :], "assistant") == ["Done.", "Done."]


@_LOSING
@pytest.mark.django_db(transaction=True)
async def test_an_older_run_that_answered_like_a_later_one_drops_the_turns_after_it(
    strategy: Any,
) -> None:
    thread = await _thread(strategy(1))
    await thread.turn("m1", answer="Hello.")
    await thread.turn("m2", source="m1", calls=2)
    saved = thread.row
    await thread.turn("m3", source="m2")

    await thread.turn("m4", source="m2")

    assert thread.row[: len(saved)] == saved
    assert _prompt_ids(thread.row) == ["m1", "m2", "m4"]
    assert _contents(thread.row, "assistant") == ["Hello.", "Done.", "Done."]


@_LOGS
@_LOSING
@pytest.mark.django_db(transaction=True)
async def test_an_unsaved_run_that_answered_like_one_turn_keeps_the_turns_after_it(
    strategy: Any, logs: Any
) -> None:
    thread = await _thread(strategy(1), run_store=logs())
    await thread.turn("m1", answer="Hello.")
    await thread.turn("m2", source="m1")
    await thread.turn("m3", source="m2", answer="It is blue.")
    before = thread.row
    await thread.turn("unsaved", source="m3", calls=2, killed=True)

    await thread.turn("m4", source="unsaved")

    assert "unsaved" not in _prompts(thread.seen[-1])
    assert thread.row[: len(before)] == before
    _assert_no_id_twice(thread.row)


@_LOSING
@pytest.mark.django_db(transaction=True)
async def test_an_older_run_only_its_words_tell_drops_the_turns_after_it(strategy: Any) -> None:
    thread = await _thread(strategy(1))
    await thread.turn("m1", answer="Hello.")
    await thread.turn("m2", source="m1", calls=2, answer="It is blue.")
    saved = thread.row
    await thread.turn("m3", source="m2")

    await thread.turn("m4", source="m2")

    assert thread.row[: len(saved)] == saved
    assert _prompt_ids(thread.row) == ["m1", "m2", "m4"]
    assert _contents(thread.row, "assistant") == ["Hello.", "It is blue.", "Done."]


@pytest.mark.django_db(transaction=True)
async def test_a_note_that_ends_like_a_shortened_prompt_is_not_a_copy_of_a_stored_one() -> None:
    thread = await _thread(_summarizing(2))
    await thread.turn("m1", answer="Hello.")
    await thread.turn("m2", "look at it", source="m1")
    await thread.turn("m3", source="m2", answer="It is blue.")
    before = thread.row
    await thread.turn("unsaved", source="m3", calls=1, note="look[...]", killed=True)

    await thread.turn("m4", source="unsaved")

    assert _prompts(thread.seen[-1]) == ["look[...]", "m4"]
    assert thread.row[: len(before)] == before


# --- A resume of a run an id or its log places drops the turns after it ---


@pytest.mark.parametrize("note", [None, "a note"], ids=["plain", "note"])
@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_a_run_its_log_shows_saved_drops_the_turns_after_it(
    strategy: Any, keep: int, note: str | None
) -> None:
    thread = await _thread(strategy(keep), run_store=DefaultRunStore())
    await thread.turn("m1")
    await thread.turn("m2", source="m1", calls=3, note=note, answer="It is blue.")
    saved = thread.row
    await thread.turn("m3", source="m2")

    await thread.turn("m4", source="m2")

    assert thread.row[: len(saved)] == saved
    assert _prompt_ids(thread.row) == ["m1", "m2", "m4"]


@LOGS
@pytest.mark.django_db(transaction=True)
async def test_a_run_asked_again_that_answered_like_an_earlier_turn_is_told_from_it(
    copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    # The log says the run was posted m2, and its answer reads like that of m1.
    thread = await _thread(_summarizing(1), run_store=DefaultRunStore())
    await thread.turn("m1")
    await thread.turn("m2", source="m1", answer="It is blue.")
    await thread.turn("m3", source="m2", answer="It is red.")
    before = thread.row
    again = {"before": [], "source": "m1", "calls": 2, "killed": True}
    await thread.turn("m2", run_id="again", **again)

    await thread.turn("m4", source="again")

    if copied:
        assert _prompt_ids(thread.row) == ["m1", "m2", "m4"]
        assert "It is blue." not in str(thread.row)
        return
    assert thread.row[: len(before)] == before
    assert _prompt_ids(thread.row) == ["m1", "m2", "m3", "m4"]


@_KEEPS
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_run_that_still_has_its_prompt_drops_the_turns_that_answer_the_same(
    strategy: Any, keep: int
) -> None:
    thread = await _thread(strategy(keep))
    await thread.turn("m1")
    await thread.turn("m2", "long " * 200, source="m1")
    saved = thread.row
    await thread.turn("m3", source="m2")

    await thread.turn("m4", source="m2")

    assert thread.row[: len(saved)] == saved
    assert _prompt_ids(thread.row) == ["m1", "m2", "m4"]


@pytest.mark.django_db(transaction=True)
@_LOGS
async def test_a_killed_prompt_is_not_taken_for_one_of_another_branch_that_reads_the_same(
    logs: Any,
) -> None:
    store = _KilledStore()
    replies = list("abcd")

    async def stream(_messages: list[ModelMessage], _info: Any) -> Any:
        yield replies.pop(0)

    user = await _user_named("twin")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        run_store=logs(),
    )

    async def turn(run: str, name: str, content: str, **resume: str) -> None:
        body = _body([_user(name, content)], run_id=run)
        await _drain(await view(_post(body), **resume))

    await turn("r1", "u1", "one")
    await turn("r2", "u2", "same", resume_from="r1")
    store.killed = True
    await turn("r3", "u3", "same", resume_from="r1")
    store.killed = False
    await turn("r4", "u4", "four", resume_from="r3")

    assert [row["id"] for row in _row(store) if row["role"] == "user"] == ["u1", "u3", "u4"]
