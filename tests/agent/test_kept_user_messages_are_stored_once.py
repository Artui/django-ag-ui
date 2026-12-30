from __future__ import annotations

from base64 import b64encode
from types import SimpleNamespace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import FunctionToolset, RunContext, Tool
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SummarizingCompaction, pin

from django_ag_ui.agent import agent_session
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.utils import prompt_marks
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore, _said
from tests.agent.test_agui_view import _drain, _post, _registry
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

_CALLS = pytest.mark.parametrize("calls", [1, 2, 3])
_VISIBILITY = pytest.mark.parametrize("private", [True, False], ids=["private", "public"])
_PICKED = {"id": "picked-1", "role": "tool", "toolCallId": "picked", "content": "1"}
_LONG = "a long question " * 10


class _KeepingThread:
    """A thread whose runs compact with ``keep_user_messages`` after each long tool result."""

    def __init__(self, user: Any, *, private: bool = True, **options: Any) -> None:
        self.store = _KilledStore()
        self.seen: list[list[ModelMessage]] = []
        self.summaries = 0
        self.enqueues: Any = None
        self.picks = False
        self._calls = self._called = self._answers = 0
        self._fails = False
        strategy = SummarizingCompaction(
            model=FunctionModel(self._summarize),
            **{"keep_messages": 2, "keep_user_messages": True, **options},
        )
        visibility: dict[str, Any] = {"ui_visibility": "private"} if private else {}
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=DefaultStepStore,
            conversation_store=self.store,
            get_user=lambda _request: user,
            capabilities=[strategy, CompactionThreshold(tokens=100)],
            toolsets=[FunctionToolset([Tool(self._look, name="look", **visibility)])],
        )

    def _summarize(self, _messages: list[ModelMessage], _info: Any) -> ModelResponse:
        self.summaries += 1
        return ModelResponse(parts=[TextPart("SUMMARY")])

    def _look(self, ctx: RunContext[Any]) -> str:
        if self.enqueues is not None:
            ctx.enqueue(self.enqueues)
            self.enqueues = None
        return "ok " * 200

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self._calls:
            self._calls -= 1
            self._called += 1
            yield {0: DeltaToolCall(name="look", json_args="{}", tool_call_id=f"c{self._called}")}
            return
        if self.picks:
            self.picks = False
            yield {0: DeltaToolCall(name="pick", json_args="{}", tool_call_id="picked")}
            return
        if self._fails:
            raise RuntimeError("the provider failed")
        self._answers += 1
        yield f"answer {self._answers}"

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def turn(self, name: str, text: Any = None, **options: Any) -> None:
        """Run ``text`` as run and message ``name``: over the row, or resuming ``source``."""
        before = [] if options.get("source") or "t1" not in self.store.rows else self.row
        await self.post([*before, {**_user(name, ""), "content": text or name}], name, **options)

    async def post(self, messages: list[dict[str, Any]], run_id: str, **options: Any) -> None:
        source = options.get("source")
        self._calls, self._fails = options.get("calls", 0), options.get("fails", False)
        self.store.killed = options.get("killed", False)
        body = _post(_body(messages, run_id=run_id, tools=[_PICK]))
        answered = await self._view(body, **({"resume_from": source} if source else {}))
        frames = _frames(await _drain(answered))
        self.store.killed = False
        assert any(frame["type"] == "RUN_ERROR" for frame in frames) is self._fails


def _holds_a_kept_copy(messages: list[ModelMessage]) -> bool:
    """Whether the harness marked a prompt as its copy, with text where metadata may be a dict."""
    return any(
        isinstance(item, TextContent) and isinstance(item.metadata, str)
        for message in messages
        for part in message.parts
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
        for item in part.content
    )


async def _two_turns(**options: Any) -> _KeepingThread:
    thread = _KeepingThread(await _user_named("keeper"), **options)
    await thread.turn("first")
    await thread.turn("second", source="first")
    return thread


def _steps(calls: int, *, private: bool) -> list[str]:
    return [] if private else ["call", "result"] * calls


@_VISIBILITY
@_CALLS
@pytest.mark.parametrize("source", ["second", None], ids=["resumed", "ordinary"])
@pytest.mark.django_db(transaction=True)
async def test_a_turn_that_compacts_after_each_call_is_saved_with_each_prompt_once(
    source: str | None, calls: int, private: bool
) -> None:
    thread = await _two_turns(private=private)
    before = thread.row

    await thread.turn("third", source=source, calls=calls)

    assert thread.summaries >= calls
    assert _holds_a_kept_copy(thread.seen[-1])
    after = thread.row
    assert after[: len(before)] == before
    steps = _steps(calls, private=private)
    assert _said(after[len(before) :]) == ["third", *steps, "answer 3"]
    _assert_no_id_twice(after)


@_VISIBILITY
@_CALLS
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_a_history_with_a_kept_copy_answers(calls: int, private: bool) -> None:
    thread = await _two_turns(private=private)
    await thread.turn("third", source="second", calls=calls)
    before = thread.row
    thread.seen.clear()

    await thread.turn("fourth", source="third")

    assert _holds_a_kept_copy(thread.seen[0])
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["fourth", "answer 4"]
    _assert_no_id_twice(thread.row)


@_VISIBILITY
@_CALLS
@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_a_run_that_was_never_saved_stores_its_prompt_from_the_copy(
    calls: int, private: bool
) -> None:
    thread = await _two_turns(private=private)
    before = thread.row
    await thread.turn("third", source="second", calls=calls, killed=True)
    assert thread.row == [*before, _user("third", "third")]

    await thread.turn("fourth", source="third")

    after = thread.row
    assert after[: len(before)] == before
    assert _contents(after, "user") == ["first", "second", "third", "fourth"]
    assert _said(after)[-3:] == ["answer 3", "fourth", "answer 4"]
    _assert_no_id_twice(after)


@pytest.mark.parametrize("killed", [False, True])
@_CALLS
@pytest.mark.django_db(transaction=True)
async def test_a_prompt_typed_twice_is_stored_twice(calls: int, killed: bool) -> None:
    thread = _KeepingThread(await _user_named("keeper"))
    await thread.turn("m1", "go on")
    await thread.turn("m2", "go on", source="m1", calls=calls, killed=killed)

    await thread.turn("m3", "go on", source="m2")

    assert [m["id"] for m in thread.row if m["role"] == "user"] == ["m1", "m2", "m3"]
    assert _contents(thread.row, "user") == ["go on"] * 3


@pytest.mark.django_db(transaction=True)
async def test_an_unsaved_prompt_that_reads_like_a_later_stored_one_takes_its_place() -> None:
    thread = await _two_turns()
    await thread.turn("m3", "go on", source="second", calls=1, killed=True)
    await thread.turn("m4", "go on", source="second")

    await thread.turn("m5", "go on", source="m3")

    prompts = [m["id"] for m in thread.row if m["role"] == "user"]
    assert prompts == ["first", "second", "m3", "m5"]
    assert _said(thread.row)[-4:] == ["go on", "answer 3", "go on", "answer 5"]


@pytest.mark.parametrize("keeps", [True, False])
@pytest.mark.django_db(transaction=True)
async def test_a_failed_turns_prompt_is_not_added_again_when_a_later_run_was_never_saved(
    keeps: bool,
) -> None:
    # The unanswered prompt and the next one reach the history as one request, under one id.
    thread = await _two_turns(keep_user_messages=keeps, keep_messages=3)
    await thread.turn("third", source="second", fails=True)
    before = thread.row
    assert _contents(before, "user") == ["first", "second", "third"]
    await thread.turn("fourth", calls=1, killed=True)

    await thread.turn("fifth", source="fourth")

    after = thread.row
    assert after[: len(before)] == before
    assert _contents(after, "user") == ["first", "second", "third", "fourth", "fifth"]
    _assert_no_id_twice(after)


@pytest.mark.parametrize("keeps", [True, False])
@pytest.mark.django_db(transaction=True)
async def test_a_failed_turns_image_is_not_added_again_when_a_later_run_was_never_saved(
    keeps: bool,
) -> None:
    thread = await _two_turns(keep_user_messages=keeps, keep_messages=3)
    source = {"type": "url", "value": "https://example.com/a.png", "mimeType": "image/png"}
    image = {"id": "third", "role": "user", "content": [{"type": "image", "source": source}]}
    await thread.post([*thread.row, image], "third", source="second", fails=True)
    before = thread.row
    await thread.turn("fourth", calls=1, killed=True)

    await thread.turn("fifth", source="fourth")

    after = thread.row
    assert after[: len(before)] == before
    assert _contents(after[len(before) :], "user") == ["fourth", "fifth"]


@pytest.mark.django_db(transaction=True)
async def test_a_shortened_copy_that_lost_its_id_is_not_added_to_the_whole_prompt() -> None:
    thread = _KeepingThread(await _user_named("keeper"), keep_user_messages_max_chars=60)
    await thread.turn("first")
    await thread.turn("second", _LONG, source="first")
    before = thread.row
    await thread.turn("third", source="second", calls=1, killed=True)
    # This run's history opens with one request that joins the two copies under the last one's id.
    await thread.turn("fourth", source="third", killed=True)

    await thread.turn("fifth", source="fourth")

    after = thread.row
    assert after[: len(before)] == before
    assert _contents(after, "user") == ["first", _LONG, "third", "fourth", "fifth"]


@pytest.mark.parametrize("calls", [1, 3])
@pytest.mark.django_db(transaction=True)
async def test_a_pinned_message_does_not_break_a_dump(calls: int) -> None:
    thread = await _two_turns()
    thread.enqueues = ModelRequest(parts=[pin("remember this")])
    await thread.turn("third", source="second", calls=calls)

    await thread.turn("fourth", source="third")

    assert "remember this" in str(thread.seen[-1])
    assert str(thread.row).count("remember this") <= 1
    assert _contents(thread.row, "user") == ["first", "second", "third", "fourth"]


@_CALLS
@pytest.mark.django_db(transaction=True)
async def test_a_kept_copy_shows_the_metadata_its_author_wrote(calls: int) -> None:
    thread = await _two_turns()
    noted = TextContent("a note", metadata={"source": "wake"})
    thread.enqueues = ModelRequest(parts=[UserPromptPart([noted])])

    await thread.turn("third", source="second", calls=calls)

    [activity] = [m for m in thread.row if m["role"] == "activity"]
    [entry] = activity["content"]["messages"]
    assert (entry["content"], entry["metadata"]) == ("a note", {"source": "wake"})
    assert _contents(thread.row, "user") == ["first", "second", "third"]


@pytest.mark.django_db(transaction=True)
async def test_a_note_a_tool_enqueued_is_not_added_beside_its_activity() -> None:
    thread = await _two_turns()
    thread.enqueues = "a note"
    await thread.turn("third", source="second", calls=1)
    before = thread.row
    await thread.turn("fourth", killed=True)

    await thread.turn("fifth", source="fourth")

    assert thread.row[: len(before)] == before
    assert str(thread.row).count("a note") == 1
    assert _contents(thread.row, "user") == ["first", "second", "third", "fourth", "fifth"]


def test_a_prompt_shows_the_first_metadata_that_says_something() -> None:
    marks: list[Any] = ["a mark", {}, {1: "wake"}, {"source": "later"}]
    content = [TextContent("text", metadata=mark) for mark in marks]

    assert prompt_marks([ModelRequest(parts=[UserPromptPart(content)])]) == [{1: "wake"}]
    assert prompt_marks([ModelRequest(parts=[UserPromptPart(content[:2])])]) == [None]


@pytest.mark.django_db(transaction=True)
async def test_a_turn_that_answers_a_browser_tool_adds_no_earlier_prompt() -> None:
    # The copy of "third" and the note is one request with no id, and no run made it.
    thread = _KeepingThread(await _user_named("keeper"))
    await thread.turn("first")
    thread.enqueues, thread.picks = "a note", True
    await thread.turn("third", calls=1)
    before = thread.row
    assert _said(before)[-1] == "call"

    await thread.post([*before, _PICKED], "fourth", calls=2)

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["result", "answer 2"]


@pytest.mark.parametrize(
    "first",
    [
        ModelResponse(parts=[TextPart("an answer")]),
        ModelRequest(parts=[ToolReturnPart("look", "ok", "c1")]),
        ModelRequest(parts=[UserPromptPart("a note")], run_id="this"),
    ],
    ids=["answer", "result", "own-note"],
)
def test_what_a_run_made_is_never_taken_for_an_earlier_prompt(first: ModelMessage) -> None:
    earlier = [ModelRequest(parts=[UserPromptPart("copy")], run_id=name) for name in (None, "past")]
    result = SimpleNamespace(run_id="this", new_messages=lambda: [*earlier, first])

    assert agent_session._without_earlier_prompts(result, set()) == [first]


def test_a_run_that_made_nothing_after_the_copies_adds_nothing() -> None:
    copy = ModelRequest(parts=[UserPromptPart("copy")])
    result = SimpleNamespace(run_id="this", new_messages=lambda: [copy])

    assert agent_session._without_earlier_prompts(result, set()) == []


# --- A prompt that only looks like a stored one ---


def _showing(name: str, text: str, *, inline: bool = False) -> list[dict[str, Any]]:
    """``text`` beside the image ``name``, by its address or with its bytes."""
    source = {"type": "url", "value": f"https://example.com/{name}.png", "mimeType": "image/png"}
    if inline:
        data = b64encode(name.encode()).decode()
        source = {"type": "data", "value": data, "mimeType": "image/png"}
    return [{"type": "text", "text": text}, {"type": "image", "source": source}]


async def _after_an_unsaved_prompt(
    stored: Any, unsaved: Any, *, unnamed: bool = False
) -> _KeepingThread:
    """A branch without ``stored`` is resumed; an ``unnamed`` prompt shares the next's request."""
    thread = await _two_turns()
    before = thread.row
    await thread.turn("lost", unsaved, source="second", calls=1, killed=True)
    source = "lost"
    if unnamed:
        await thread.turn("after", "one more question", source="lost", calls=1, killed=True)
        source = "after"
    await thread.turn("next", "a longer question", source=source, killed=True)
    await thread.turn("stored", stored, source="second")
    assert _prompt_ids(thread) == ["first", "second", "stored"]

    await thread.turn("new", source="next")

    assert thread.row[: len(before)] == before
    _assert_no_id_twice(thread.row)
    return thread


def _prompt_ids(thread: _KeepingThread) -> list[str]:
    return [message["id"] for message in thread.row if message["role"] == "user"]


_BRANCH = ["first", "second", "lost", "next", "new"]


@pytest.mark.parametrize("inline", [False, True], ids=["address", "bytes"])
@pytest.mark.django_db(transaction=True)
async def test_a_prompt_with_the_text_of_a_stored_one_is_stored_with_its_own_file(
    inline: bool,
) -> None:
    stored, unsaved = (_showing(name, "look", inline=inline) for name in "ab")

    thread = await _after_an_unsaved_prompt(stored, unsaved)

    assert _prompt_ids(thread) == _BRANCH
    assert _contents(thread.row, "user") == ["first", "second", unsaved, *_AFTER]


@pytest.mark.parametrize(
    ("stored", "unsaved"),
    [("go on", "go on"), ("fix the bug", "fix[...]"), ("fix[...]", "fix[...]")],
    ids=["same", "ends-like-a-shortened-one", "same-ending"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_typed_prompt_that_reads_like_a_stored_one_is_told_from_it(
    stored: str, unsaved: str
) -> None:
    thread = await _after_an_unsaved_prompt(stored, unsaved)

    assert _prompt_ids(thread) == _BRANCH
    assert _contents(thread.row, "user") == ["first", "second", unsaved, *_AFTER]


_AFTER = ["a longer question", "new"]


@pytest.mark.parametrize("inline", [False, True], ids=["address", "bytes"])
@pytest.mark.django_db(transaction=True)
async def test_a_file_tells_a_prompt_that_lost_its_id_from_a_stored_one(inline: bool) -> None:
    stored, unsaved = (_showing(name, "look", inline=inline) for name in "ab")

    thread = await _after_an_unsaved_prompt(stored, unsaved, unnamed=True)

    said = ["first", "second", unsaved, "one more question", *_AFTER]
    assert _contents(thread.row, "user") == said


@pytest.mark.django_db(transaction=True)
async def test_a_typed_ending_is_not_taken_for_a_shortened_prompt() -> None:
    # The copy of the longer prompt beside it is whole, so the compaction shortened neither.
    thread = await _after_an_unsaved_prompt("fix the bug", "fix[...]", unnamed=True)

    said = ["first", "second", "fix[...]", "one more question", *_AFTER]
    assert _contents(thread.row, "user") == said
