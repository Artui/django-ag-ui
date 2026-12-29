from __future__ import annotations

import asyncio
import base64
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from ag_ui.core import AssistantMessage, FunctionCall, Message, ToolCall, UserMessage
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    StoredRun,
    StoredRunEvent,
    StoredRunLog,
    StoredThreadRun,
)
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SlidingWindowCompaction, SummarizingCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.full_transcript import full_transcript
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.agent.types.saved_run import SavedRun
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.unsaved_runs import unsaved_runs
from django_ag_ui.agent.unsaved_since import unsaved_since
from django_ag_ui.agent.utils import queued_record
from django_ag_ui.agent.with_unsaved_prompts import with_unsaved_prompts
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore, _summarizer
from tests.agent.test_agui_view import _drain, _post, _registry
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _route, _server
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _contents,
    _prompts,
    _row,
    _user,
    _user_named,
)
from tests.agent.without_thread_copies import LOGS, without_thread_copies
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)


def _sliding(keep: int = 1) -> SlidingWindowCompaction[Any]:
    return SlidingWindowCompaction(keep_messages=keep)


def _summarizing(keep: int = 1, **options: Any) -> SummarizingCompaction[Any]:
    return SummarizingCompaction(model=_summarizer(), keep_messages=keep, **options)


def _copying(keep: int = 1) -> SummarizingCompaction[Any]:
    return _summarizing(keep, keep_user_messages=True)


class _KilledRuns(DefaultRunStore):
    """A run store whose worker can die: a run ``killed`` logs no end and keeps its claim."""

    def __init__(self) -> None:
        super().__init__()
        self.killed = False
        self.reads: list[tuple[str, int | None]] = []
        self.first: list[Any] = []

    async def read(self, run_id: str, **options: Any) -> list[RunLogEntry]:
        self.reads.append((run_id, options.get("limit")))
        return await super().read(run_id, **options)

    async def append(self, run_id: str, events: Sequence[Any], *, request: Any) -> int | None:
        if self.killed:
            events = [event for event in events if event["type"] != "RUN_FINISHED"]
        first, self.first = self.first, []
        return await super().append(run_id, [*first, *events], request=request)

    async def finish(self, *args: Any, **options: Any) -> bool:
        if not self.killed:
            return await super().finish(*args, **options)
        lapsed = timezone.now() - timedelta(seconds=1)
        await StoredThreadRun.objects.aupdate(lease_expires_at=lapsed)
        return True


class _Thread:
    """A thread whose tool returns a long text, so that each run compacts between its steps."""

    def __init__(self, user: Any, strategy: AbstractCapability[Any], **options: Any) -> None:
        self.user = user
        self.store = _KilledStore()
        self.runs = _KilledRuns()
        self.seen: list[list[ModelMessage]] = []
        self._notes: list[Sequence[str]] = []
        self._called = 0
        self._fails = False
        self.options: dict[str, Any] = {
            "model": FunctionModel(stream_function=self._stream),
            "conversation_store": self.store,
            "step_store": DefaultStepStore,
            "run_store": self.runs,
            "capabilities": [strategy, CompactionThreshold(tokens=60)],
            "toolsets": [FunctionToolset([self._look])],
        }
        owner = {"get_user": lambda _request: user}
        self._view = DjangoAGUIView(_registry(), **{**self.options, **owner, **options})

    def _look(self, ctx: RunContext[Any]) -> str:
        for note in self._notes.pop(0):
            ctx.enqueue(note)
        return "ok " * 200

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self._fails and not self._notes:
            raise RuntimeError("provider down")
        if self._notes:
            self._called += 1
            yield {0: DeltaToolCall("_look", "{}", tool_call_id=f"c{self._called}")}
        else:
            yield f"Answer {len(self.seen)}."

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    def begins(self, *, killed: bool = False, fails: bool = False, notes: Any = ((),)) -> None:
        """Script the next run's calls by what each enqueues; ``fails`` raises after the last."""
        self._notes, self._fails = list(notes), fails
        self.store.killed = self.runs.killed = killed

    async def turn(self, name: str, content: Any = None, **options: Any) -> None:
        """Run the message ``name`` as run ``name``."""
        scripted = ("killed", "fails", "notes")
        self.begins(**{key: options[key] for key in scripted if key in options})
        posted = options.get("posted", [{**_user(name, ""), "content": content or name}])
        source = options.get("source")
        body = _body(posted, run_id=name, thread_id=options.get("thread_id", "t1"))
        answer = await self._view(_post(body), **({"resume_from": source} if source else {}))
        assert answer.status_code == 200
        await _drain(answer)
        self.begins()


async def _thread(name: str, strategy: AbstractCapability[Any], **options: Any) -> _Thread:
    return _Thread(await _user_named(name), strategy, **options)


async def _saved_and_killed(strategy: Any, content: Any = None, **options: Any) -> list[_Thread]:
    """Two threads alike but for the second run of one, which is killed before its save."""
    threads = []
    for killed in (False, True):
        thread = await _thread(f"typist-{killed}", strategy())
        await thread.turn("m1", options.get("first"), notes=[])
        await thread.turn("m2", content, source="m1", killed=killed, **options)
        await thread.turn("m3", source="m2", notes=[])
        threads.append(thread)
    return threads


def _asked(thread: _Thread) -> list[tuple[str, Any]]:
    """The id of each prompt the thread holds as the user's, and what it says."""
    _assert_no_id_twice(thread.row)
    return [(m["id"], m["content"]) for m in thread.row if m["role"] == "user"]


def _ids(thread: _Thread) -> list[str]:
    return [name for name, _ in _asked(thread)]


_STRATEGIES = pytest.mark.parametrize("strategy", [_sliding, _summarizing, _copying])
_LOSING = pytest.mark.parametrize("strategy", [_sliding, _summarizing])


@pytest.mark.parametrize(
    "notes",
    [[[]], [["a note"]], [["m2"]]],
    ids=["alone", "before-a-note", "before-a-note-that-reads-like-it"],
)
@_STRATEGIES
async def test_the_prompt_of_a_killed_run_is_stored_as_a_saved_run_stores_it(
    strategy: Any, notes: Any
) -> None:
    saved, killed = await _saved_and_killed(strategy, notes=notes)

    assert _asked(killed) == [("m1", "m1"), ("m2", "m2"), ("m3", "m3")]
    assert _shape(killed.row) == _shape(saved.row)


@_LOSING
async def test_the_model_is_sent_the_compacted_history_without_the_prompt(strategy: Any) -> None:
    saved, killed = await _saved_and_killed(strategy)

    assert is_compacted(killed.seen[-1])
    assert _prompts(killed.seen[-1]) == _prompts(saved.seen[-1])
    assert "m2" not in _prompts(killed.seen[-1])


@_STRATEGIES
async def test_a_prompt_that_reads_like_an_earlier_one_is_stored_once(strategy: Any) -> None:
    saved, killed = await _saved_and_killed(strategy, "again", first="again")

    assert _asked(killed) == [("m1", "again"), ("m2", "again"), ("m3", "m3")]
    assert _shape(killed.row) == _shape(saved.row)


@pytest.mark.parametrize("notes", [[[]], [["m2"]]], ids=["alone", "before-a-note-that-reads-so"])
@_STRATEGIES
async def test_a_prompt_the_compaction_kept_is_stored_once(strategy: Any, notes: Any) -> None:
    saved, killed = await _saved_and_killed(lambda: strategy(3), notes=notes)

    assert is_compacted(killed.seen[-1])
    assert "m2" in str(killed.seen[-1])
    assert _asked(killed) == [("m1", "m1"), ("m2", "m2"), ("m3", "m3")]
    assert _shape(killed.row) == _shape(saved.row)


@pytest.mark.parametrize("text", [None, "again"], ids=["different", "the-same"])
@pytest.mark.parametrize("keep", [1, 2, 3])
@_STRATEGIES
async def test_the_prompts_of_a_run_killed_twice_are_each_stored_once(
    strategy: Any, keep: int, text: str | None
) -> None:
    thread = await _thread("unlucky", strategy(keep))
    await thread.turn("m1", text, notes=[])
    before = thread.row
    await thread.turn("m2", text, source="m1", killed=True)
    await thread.turn("m3", text, source="m2", killed=True)

    await thread.turn("m4", text, source="m3", notes=[])

    names = ["m1", "m2", "m3", "m4"]
    assert _asked(thread) == [(name, text or name) for name in names]
    assert thread.row[: len(before)] == before
    # What each run did, where the compaction left any of it, follows what it was asked.
    places = {m["id"]: at for at, m in enumerate(thread.row)}
    calls = {c["id"]: at for at, m in enumerate(thread.row) for c in m.get("toolCalls") or ()}
    assert places["m3"] < calls["c2"] < places["m4"]
    assert places["m2"] < calls.get("c1", places["m3"]) <= places["m3"]


@pytest.mark.parametrize("keep", [1, 3])
@_STRATEGIES
async def test_the_prompts_of_a_thread_that_was_never_saved_are_each_stored_once(
    strategy: Any, keep: int
) -> None:
    thread = await _thread("newcomer", strategy(keep))
    said = [("m1", "one"), ("m2", "two"), ("m3", "three"), ("m4", "four")]
    for (name, text), source in zip(said, [None, "m1", "m2"], strict=False):
        await thread.turn(name, text, source=source, killed=True)

    await thread.turn("m4", "four", source="m3", notes=[])

    assert _asked(thread) == said


async def test_two_prompts_of_one_post_are_stored_in_their_order() -> None:
    posted = [_user("m2", "one"), _user("m2b", "two")]
    saved, killed = await _saved_and_killed(_sliding, posted=posted)

    assert _asked(killed) == [("m1", "m1"), ("m2", "one"), ("m2b", "two"), ("m3", "m3")]
    assert _shape(killed.row) == _shape(saved.row)


async def test_two_prompts_of_one_post_the_compaction_kept_are_stored_once() -> None:
    posted = [_user("m2", "one"), _user("m2b", "two")]
    _, killed = await _saved_and_killed(lambda: _copying(3), posted=posted)

    assert _asked(killed) == [("m1", "m1"), ("m2", "one"), ("m2b", "two"), ("m3", "m3")]


async def test_a_prompt_posted_again_by_the_resume_is_stored_once_as_its_new_turn() -> None:
    thread = await _thread("retrier", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2", notes=[], posted=[_user("m2", "m2")])

    assert _ids(thread) == ["m1", "m2"]
    # The model was sent the call the killed run had made, so the thread holds it before the prompt.
    assert [message["role"] for message in thread.row][-5:] == [
        *("assistant", "tool", "assistant"),
        *("user", "assistant"),
    ]


async def test_a_client_that_posts_its_whole_thread_gets_the_prompt_in_its_place() -> None:
    thread = await _thread("whole", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    said = {"id": "partial", "role": "assistant", "content": "a partial answer"}

    posted = [*thread.row, _user("m2", "m2"), said, _user("m3", "m3")]
    await thread.turn("m3", source="m2", notes=[], posted=posted)

    assert _ids(thread) == ["m1", "m2", "m3"]


def _left_with(answer: str, run_id: str) -> list[ModelMessage]:
    """A history whose compaction left ``run_id`` its last answer only."""
    summary = ModelRequest(parts=[CompactionPart("a summary")])
    return [summary, ModelResponse(parts=[TextPart(answer)], run_id=run_id)]


async def _looked_up(thread: _Thread, run_id: str, row: list[Message]) -> list[str]:
    owner = SimpleNamespace(user=thread.user)
    history = _left_with("Done.", run_id)
    options: dict[str, Any] = {"history": history, "row": row, "thread_id": "t1", "request": owner}
    found = await unsaved_runs(thread.runs, DefaultStepStore(owner), run_id, **options)
    return [run.run_id for run in found]


async def test_a_run_that_answers_like_a_stored_turn_is_told_by_its_log() -> None:
    thread = await _thread("alike", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    row: list[Message] = [
        UserMessage(id="m1", content="m1"),
        AssistantMessage(id="a1", content="Done."),
    ]

    assert await _looked_up(thread, "m2", row) == ["m2"]
    history = _left_with("Done.", "m2")
    assert unsaved_since(history, row) is None
    assert unsaved_since(history, row, unsaved={"m2"}) == 1


async def test_a_run_counts_as_saved_only_where_the_thread_holds_its_prompt_as_posted() -> None:
    thread = await _thread("proven", _sliding())
    await thread.turn("m1", notes=[])
    owner = SimpleNamespace(user=thread.user)
    called = ModelResponse(parts=[ToolCallPart("look", {}, tool_call_id="c1")], run_id="m1")
    unanswered = ModelRequest(parts=[SystemPromptPart("go on")])
    call = ToolCall(id="c1", function=FunctionCall(name="look", arguments="{}"))
    for text, saved in (("m1", ["m1"]), ("edited since", [])):
        row: list[Message] = [
            UserMessage(id="m1", content=text),
            AssistantMessage(id="a1", content="Done.", tool_calls=[call]),
        ]
        found = await unsaved_runs(
            thread.runs,
            DefaultStepStore(owner),
            "m1",
            history=[*_left_with("Done.", "m1"), called, unanswered],
            row=row,
            thread_id="t1",
            request=owner,
        )
        assert [run.run_id for run in found if isinstance(run, SavedRun)] == saved
        assert len(found) == len(saved)


async def test_a_run_cut_from_its_thread_is_found_however_soon_it_ended() -> None:
    thread = await _thread("brief", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    ends = ["RUN_STARTED", "RUN_FINISHED"]
    await StoredRunEvent.objects.exclude(event__type__in=ends).adelete()

    assert await _looked_up(thread, "m2", [UserMessage(id="m1", content="m1")]) == ["m2"]


def _showing(source: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"type": "text", "text": "what is this"}, {"type": "image", "source": source}]


_LINKED = _showing({"type": "url", "value": "https://example.com/cat.png"})
_INLINE = _showing(
    {"type": "data", "value": base64.b64encode(b"a cat").decode(), "mimeType": "image/png"}
)


@_LOSING
async def test_a_prompt_with_a_linked_file_is_stored_with_it(strategy: Any) -> None:
    saved, killed = await _saved_and_killed(strategy, _LINKED)

    assert _asked(killed)[1] == ("m2", _LINKED)
    assert _shape(killed.row) == _shape(saved.row)


@_LOSING
async def test_a_file_sent_as_bytes_is_not_in_the_log_of_a_connected_run(strategy: Any) -> None:
    saved, killed = await _saved_and_killed(strategy, _INLINE)

    assert _asked(saved)[1] == ("m2", _INLINE)
    assert _asked(killed)[1] == ("m2", _INLINE[:1])
    assert _ids(killed) == ["m1", "m2", "m3"]


async def test_a_prompt_the_compaction_kept_keeps_the_file_the_log_lacks() -> None:
    saved, killed = await _saved_and_killed(lambda: _sliding(3), _INLINE)

    assert is_compacted(killed.seen[-1])
    assert _asked(killed) == _asked(saved)


@pytest.mark.parametrize("content", [_LINKED, _INLINE, "two"], ids=["linked", "inline", "text"])
async def test_a_prompt_a_compaction_joined_to_another_is_stored_once(content: Any) -> None:
    thread = await _thread("joined", _copying(5))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", content, source="m1", killed=True)
    await thread.turn("m3", source="m2", killed=True)
    await thread.turn("m4", source="m3", killed=True)

    await thread.turn("m5", source="m4", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3", "m4", "m5"]


def _copies(*files: Any) -> tuple[list[UserMessage], dict[str, SaidPrompt]]:
    """Joined copies that all say the same, each beside the ``files`` it shows."""
    copies = [UserMessage(id=f"copy-{at}", content="again") for at in range(len(files))]
    return copies, {
        copy.id: SaidPrompt(id=copy.id, text="again", files=shown)
        for copy, shown in zip(copies, files, strict=True)
    }


def test_a_lost_prompt_accounts_for_one_copy_that_reads_like_it() -> None:
    copies, prompts = _copies(frozenset(), frozenset())
    lost = [UserMessage(id="m2", content="again")]

    assert full_transcript(copies, [], unsaved=[], prompts=prompts, lost=lost) == copies[1:]


def test_a_copy_that_lacks_a_file_of_the_lost_prompt_is_another_prompt() -> None:
    copies, prompts = _copies(frozenset())
    lost = [UserMessage(id="m2", content=[{"type": "text", "text": "again"}, _LINKED[1]])]

    assert full_transcript(copies, [], unsaved=[], prompts=prompts, lost=lost) == copies


def test_a_copy_whose_files_are_not_known_is_told_by_its_text() -> None:
    copies, _ = _copies(None)
    lost = [UserMessage(id="m2", content="again")]

    assert full_transcript(copies, [], unsaved=[], lost=lost) == []


def test_a_prompt_comes_before_a_later_run_that_was_asked_nothing() -> None:
    silent = ModelResponse(parts=[TextPart("still here")], run_id="silent")
    runs = [UnsavedRun("m2", (UserMessage(id="m2", content="m2"),)), UnsavedRun("silent", ())]

    placed = with_unsaved_prompts([silent], runs, resubmitted=())

    assert [message.run_id for message in placed] == ["m2", "silent"]


@LOGS
@_LOSING
async def test_a_run_a_later_resume_cut_from_its_thread_is_stored_without_that_resumes_turn(
    strategy: Any, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _thread("brancher", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1")
    await thread.turn("m3", source="m1", notes=[])
    assert _ids(thread) == ["m1", "m3"]

    await thread.turn("m4", source="m2", notes=[])

    # Only another branch holds m3, which an older log does not show after a compaction.
    assert _ids(thread) == ["m1", *([] if copied else ["m3"]), "m2", "m4"]


@_LOSING
async def test_a_thread_that_already_lost_a_prompt_is_not_repaired(strategy: Any) -> None:
    thread = await _thread("damaged", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", notes=[])
    # As a release before this one stored it.
    held = [message for message in thread.row if message["id"] != "m2"]
    thread.store.rows["t1"] = replace(thread.store.rows["t1"], messages=held)

    await thread.turn("m4", source="m3", killed=True)
    await thread.turn("m5", source="m4", notes=[])

    assert _ids(thread) == ["m1", "m3", "m4", "m5"]


@_LOSING
async def test_a_deleted_threads_prompts_stay_deleted(strategy: Any) -> None:
    thread = await _thread("deleter", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1")
    del thread.store.rows["t1"]

    await thread.turn("m3", source="m2", notes=[])

    assert "m2" not in _ids(thread)


@LOGS
async def test_a_killed_fork_gets_its_own_prompt_after_the_thread_it_was_forked_from(
    copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _thread("forker", _summarizing())
    await thread.turn("m1", killed=True)
    await thread.turn("m2", source="m1", thread_id="t2", killed=True)

    await thread.turn("m3", source="m2", thread_id="t2", notes=[])

    before = ["m1"] if copied else []
    assert _contents(_row(thread.store, "t2"), "user") == [*before, "m2", "m3"]


@LOGS
@pytest.mark.parametrize("pruned", ["the-log", "the-steps"])
async def test_the_log_of_one_run_gives_the_thread_where_a_record_of_the_run_before_is_gone(
    pruned: str, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _thread("pruned", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", killed=True)
    if pruned == "the-log":
        await StoredRunLog.objects.filter(run_id="m2").adelete()
    else:
        await StoredRun.objects.filter(run_id="m2").adelete()

    await thread.turn("m4", source="m3", notes=[])

    # An older log sends the walk to that record, which ends it.
    found = ["m3"] if pruned == "the-log" and not copied else ["m2", "m3"]
    assert _ids(thread) == ["m1", *found, "m4"]


async def test_the_walk_ends_where_the_records_name_a_run_again() -> None:
    thread = await _thread("looped", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", killed=True)
    await StoredRun.objects.filter(run_id="m2").aupdate(parent_run_id="m3")

    async with asyncio.timeout(20):
        await thread.turn("m4", source="m3", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3", "m4"]


@pytest.mark.parametrize("mount", ["steps-alone", "anonymous"])
async def test_a_mount_with_no_log_of_the_run_stores_the_thread_without_the_prompt(
    mount: str,
) -> None:
    options: dict[str, Any] = {"run_store": None}
    if mount == "anonymous":
        keeper = SimpleNamespace(user=await _user_named("keeper"))
        options = {
            "get_user": lambda _request: AnonymousUser(),
            "require_authenticated": False,
            "step_store": lambda _request: DefaultStepStore(keeper),
        }
    thread = await _thread("unlogged", _sliding(), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2", notes=[])

    assert _ids(thread) == ["m1", "m3"]
    assert thread.runs.reads == []


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
async def test_a_resume_reads_a_log_only_for_a_run_its_thread_lacks(
    killed: bool,
) -> None:
    thread = await _thread("counted", _sliding())
    await thread.turn("m1", notes=[], killed=killed)
    await thread.turn("m2", source="m1", killed=killed)
    assert thread.runs.reads == ([("m1", None)] if killed else [])
    thread.runs.reads.clear()

    await thread.turn("m3", source="m2", notes=[])

    assert thread.runs.reads == ([("m2", None), ("m1", 3)] if killed else [])


async def test_only_the_log_of_the_resumed_run_is_read_whole() -> None:
    _, killed = await _saved_and_killed(_sliding)

    assert killed.runs.reads == [("m2", None)]


async def test_a_mount_that_stores_no_thread_reads_no_log() -> None:
    thread = await _thread("forgetful", _summarizing(), conversation_store=NullConversationStore())
    await thread.turn("m1", killed=True)
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2", notes=[])

    assert is_compacted(thread.seen[-1])
    assert thread.runs.reads == []


async def test_a_log_that_opens_with_a_workers_inbox_mark_still_gives_the_prompt() -> None:
    thread = await _thread("marked", _sliding())
    await thread.turn("m1", notes=[])
    thread.runs.first = [queued_record({"inbox_mark": 3})]
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3"]


@pytest.mark.parametrize("content", ["m2", _LINKED, _INLINE], ids=["text", "linked", "inline"])
async def test_a_prompt_a_worker_ran_is_stored_whole(content: Any) -> None:
    thread = await _thread("queued", _sliding())
    late = SimpleNamespace(enqueue=lambda *args, **options: queue.enqueue(*args, **options))
    server = _server(_Model(), late, **thread.options)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    for name, said, source, script in [
        ("m1", "m1", None, {"notes": []}),
        ("m2", content, "m1", {"killed": True}),
        ("m3", "m3", "m2", {"notes": []}),
    ]:
        thread.begins(**script)
        request = _queued_post(
            _queued_body(name, messages=[{**_user(name, ""), "content": said}], tools=[])
        )
        resumes = {"resume_from": source} if source else {}
        response = await _route(server, "resume" if source else "endpoint")(request, **resumes)
        assert response.status_code == 200
        await queue.work()

    assert _asked(thread) == [("m1", "m1"), ("m2", content), ("m3", "m3")]


def _beside(thread: _Thread, name: str) -> list[dict[str, Any]]:
    """What a client posts when it sends its whole thread and the message ``name``."""
    return [*thread.row, _user(name, name)]


@_LOSING
async def test_a_killed_runs_prompt_posted_beside_a_stored_one_is_stored(strategy: Any) -> None:
    threads = []
    for killed in (False, True):
        thread = await _thread(f"retyper-{killed}", strategy())
        await thread.turn("m1", notes=[])
        await thread.turn("m2", posted=_beside(thread, "m2"), notes=[], fails=True)
        posted = _beside(thread, "m3")
        await thread.turn("m3", posted=posted, killed=killed, notes=[(), ()])
        await thread.turn("m4", source="m3", notes=[])
        threads.append(thread)
    saved, killed = threads

    assert _asked(killed) == [(name, name) for name in ("m1", "m2", "m3", "m4")]
    # The killed run's compaction removed its first call, so the rows match up to its prompt.
    assert _shape(killed.row)[:4] == _shape(saved.row)[:4]


@_LOSING
async def test_a_queued_prompt_posted_beside_a_stored_one_is_stored(strategy: Any) -> None:
    thread = await _thread("queued-retyper", strategy())
    late = SimpleNamespace(enqueue=lambda *args, **options: queue.enqueue(*args, **options))
    server = _server(_Model(), late, **thread.options)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    for name, source, script in [
        ("m1", None, {"notes": []}),
        ("m2", None, {"notes": [], "fails": True}),
        ("m3", None, {"killed": True, "notes": [(), ()]}),
        ("m4", "m3", {"notes": []}),
    ]:
        alone = name in ("m1", "m4")
        posted = [_user(name, name)] if alone else _beside(thread, name)
        thread.begins(**script)
        request = _queued_post(_queued_body(name, messages=posted, tools=[]))
        resumes = {"resume_from": source} if source else {}
        response = await _route(server, "resume" if source else "endpoint")(request, **resumes)
        assert response.status_code == 200
        await queue.work()

    assert _asked(thread) == [(name, name) for name in ("m1", "m2", "m3", "m4")]


@pytest.mark.parametrize(
    "strategy", [lambda: _sliding(2), lambda: _summarizing(5)], ids=["sliding", "summarizing"]
)
async def test_the_walk_passes_a_run_that_was_posted_a_stored_prompt(strategy: Any) -> None:
    thread = await _thread("returner", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", posted=[_user("m1", "m1"), _user("m3", "m3")], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3", "m4"]


@_STRATEGIES
async def test_a_prompt_two_unsaved_runs_posted_is_stored_once(strategy: Any) -> None:
    thread = await _thread("repeater", strategy())
    await thread.turn("m1", killed=True)
    await thread.turn("m2", source="m1", posted=[_user("m1", "m1"), _user("m2", "m2")], killed=True)

    await thread.turn("m3", source="m2", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3"]


@_LOSING
async def test_the_walk_passes_a_run_that_was_posted_no_prompt(strategy: Any) -> None:
    thread = await _thread("continuer", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", posted=[], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _ids(thread) == ["m1", "m2", "m4"]


@_LOSING
async def test_an_unsaved_run_that_answers_like_a_stored_turn_drops_no_later_turn(
    strategy: Any,
) -> None:
    thread = await _thread("echoed", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1")
    before = thread.row
    # Killed after its tool returned; the count then restarts, to answer as the first run did.
    await thread.turn("m3", source="m2", killed=True, fails=True)
    thread.seen.clear()
    await thread.turn("m4", source="m3", posted=[], notes=[], killed=True)

    await thread.turn("m5", source="m4", notes=[])

    assert thread.row[: len(before)] == before
    assert _ids(thread) == ["m1", "m2", "m3", "m5"]
