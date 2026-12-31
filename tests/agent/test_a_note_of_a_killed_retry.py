from __future__ import annotations

from itertools import product
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.contrib.store.models import StoredRunEvent
from pydantic_ai.capabilities import CompactionThreshold

from django_ag_ui.agent.is_compacted import is_compacted
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _notes
from tests.agent.test_a_note_the_log_of_a_killed_run_holds import _Killed, _unanswered
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _summarizing,
)
from tests.agent.test_resumed_history_through_the_view import _user, _user_named
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)

_EACH = pytest.mark.parametrize("strategy", [_sliding, _summarizing, _copying, None])
_COMPACTING = pytest.mark.parametrize("strategy", [_sliding, _summarizing, _copying])
_ANSWERS = pytest.mark.parametrize("alike", [False, True], ids=["own-answers", "equal-answers"])


class _Retried(_Killed):
    """A thread whose answers can all read the same, and whose last prompt can be sent again."""

    def __init__(self, user: Any, strategy: Any, *, alike: bool, **options: Any) -> None:
        tokens = options.pop("tokens", 15)
        compacts = [] if strategy is None else [strategy, CompactionThreshold(tokens=tokens)]
        super().__init__(user, strategy, **{"capabilities": compacts, **options})
        self._alike = alike

    async def _stream(self, messages: Any, info: Any) -> Any:
        async for delta in super()._stream(messages, info):
            yield "Done." if self._alike and isinstance(delta, str) else delta

    async def retry(self, run_id: str, **options: Any) -> None:
        """Post the thread to its last prompt again, as a client's Retry does."""
        last = max(at for at, message in enumerate(self.row) if message["role"] == "user")
        await self.turn(run_id, posted=self.row[: last + 1], **options)

    def short(self) -> list[str]:
        """The thread in short, each answer as one word."""
        return ["answer" if said.startswith(("Answer", "Done")) else said for said in self.told()]


async def _retried(strategy: Any, keep: int = 1, *, alike: bool = True, **options: Any) -> _Retried:
    user = await _user_named("retrier")
    return _Retried(user, strategy and strategy(keep), alike=alike, **options)


async def _two_killed(thread: _Retried, **second: Any) -> None:
    """A first turn, its Retry killed with a note, and a second killed run after it."""
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True, notes=[["a note"]])
    await thread.turn("m3", source="again", **{"killed": True, "fails": True, **second})


@_ANSWERS
@_EACH
async def test_the_note_is_stored_once_and_in_its_turn_after_a_second_killed_run(
    strategy: Any, alike: bool
) -> None:
    thread = await _retried(strategy, alike=alike)
    await _two_killed(thread)

    await thread.turn("m4", source="m3", notes=[])

    turn = ["m1", "call", "result", "a note", "answer"]
    assert thread.short() == [*turn, "m3", "call", "result", "m4", "answer"]
    assert _notes(thread.row) == await thread.sent("again")


@_ANSWERS
@pytest.mark.parametrize(
    ("strategy", "after"),
    [
        (_sliding, []),
        (_summarizing, []),
        (_copying, ["a note"]),
        (None, ["call", "result", "a note", "answer"]),
    ],
)
async def test_without_a_copy_the_answer_that_a_killed_retry_replaced_comes_back(
    strategy: Any, after: list[str], alike: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_thread_copies(monkeypatch)
    thread = await _retried(strategy, alike=alike)
    await _two_killed(thread)

    await thread.turn("m4", source="m3", notes=[])

    turn = ["m1", "answer", *after]
    assert thread.short() == [*turn, "m3", "call", "result", "m4", "answer"]


@_ANSWERS
@_COMPACTING
async def test_the_note_goes_before_the_answer_that_the_compaction_left(
    strategy: Any, alike: bool
) -> None:
    thread = await _retried(strategy, 3, alike=alike)
    await _two_killed(thread)

    await thread.turn("m4", source="m3", notes=[])

    told = thread.short()
    assert told.index("a note") + 1 == told.index("answer") < told.index("m3")
    assert told.count("answer") == 2
    assert _notes(thread.row) == await thread.sent("again")


@pytest.mark.parametrize("notes", [[["a note"]], [["a note"], []]], ids=["last", "compacted"])
@_ANSWERS
@_EACH
async def test_the_note_is_stored_by_a_resume_of_the_killed_retry(
    strategy: Any, alike: bool, notes: Any
) -> None:
    thread = await _retried(strategy, alike=alike)
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True, notes=notes)

    await thread.turn("m3", source="again", notes=[])

    told = thread.short()
    assert told[0] == "m1"
    assert "a note" in told[1:4]
    assert told[-3:] == ["answer", "m3", "answer"]
    assert told.count("answer") == 2
    assert _notes(thread.row) == await thread.sent("again")


@LOGS
@_COMPACTING
async def test_the_note_of_each_killed_run_is_stored_in_its_own_turn(
    strategy: Any, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _retried(strategy)
    await _two_killed(thread, **_unanswered([["a second"]]))

    await thread.turn("m4", source="m3", notes=[])

    turn = ["m1", "call", "result", "a note", "answer"] if copied else ["m1", "answer"]
    assert thread.short() == [*turn, "m3", "call", "result", "a second", "m4", "answer"]


@LOGS
async def test_the_note_goes_before_a_later_prompt_that_was_itself_sent_again(
    copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _retried(_copying)
    await _two_killed(thread, fails=False)
    await thread.turn("m3-again", source="m3", posted=[_user("m3", "m3")], killed=True, fails=True)

    await thread.turn("m4", source="m3-again", notes=[])

    turn = ["m1", "call", "result", "a note", "answer"] if copied else ["m1", "answer"]
    assert thread.short()[: len(turn) + 1] == [*turn, "m3"]


async def test_the_note_of_a_retry_that_a_second_retry_replaced_is_left_out() -> None:
    thread = await _retried(_summarizing)
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True, notes=[["replaced"]])
    await thread.turn(
        "third", source="again", posted=[_user("m1", "m1")], killed=True, notes=[[], ["a note"]]
    )
    await thread.turn("m3", source="third", killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _notes(thread.row) == await thread.sent("third")


@_ANSWERS
async def test_a_second_resume_of_the_killed_retry_stores_the_note_once(alike: bool) -> None:
    thread = await _retried(_sliding, alike=alike)
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True, notes=[["a note"], []])
    await thread.turn("m3", source="again", notes=[])

    await thread.turn("m4", source="again", notes=[])

    assert _notes(thread.row) == await thread.sent("again")


@LOGS
@_ANSWERS
@_COMPACTING
async def test_a_later_resume_of_the_killed_retry_keeps_its_stored_note_once(
    strategy: Any, alike: bool, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _retried(strategy, alike=alike)
    await _two_killed(thread)
    await thread.turn("m4", source="m3", notes=[])
    turn = ["m1", "call", "result", "a note", "answer"] if copied else ["m1", "answer"]
    assert thread.short()[: len(turn)] == turn

    await thread.turn("m5", source="again", notes=[])

    told = thread.short()
    assert told[0] == "m1"
    assert told[-2:] == ["m5", "answer"]
    assert "m3" not in told
    assert _notes(thread.row) == await thread.sent("again")


@LOGS
async def test_a_saved_run_that_failed_is_not_taken_for_a_killed_one(
    copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _retried(_summarizing)
    await thread.turn("m1", fails=True, notes=[["a note"]])
    stored = thread.short()
    await thread.turn("m2", source="m1", killed=True)

    await thread.turn("m3", source="m2", notes=[])

    assert stored == ["m1", "call", "result", "a note"]
    assert thread.short()[: len(stored) + 1] == [*stored, "m2"]


async def _logless(mount: str, strategy: Any, *, alike: bool) -> _Retried:
    """A thread of a mount that has no log to read when a run is resumed."""
    options: dict[str, Any] = {} if mount == "pruned" else {"run_store": None}
    if mount == "anonymous":
        options |= {
            "get_user": lambda _request: AnonymousUser(),
            "require_authenticated": False,
            "step_store": lambda _request: thread._steps_of(SimpleNamespace(user=thread.user)),
        }
    thread = await _retried(strategy, alike=alike, **options)
    return thread


@pytest.mark.parametrize("mount", ["steps-alone", "anonymous", "pruned"])
@pytest.mark.parametrize(
    ("strategy", "alike", "kills"),
    [
        pytest.param(None, False, 2, id="whole"),
        pytest.param(None, True, 1, id="equal-answers"),
        pytest.param(_sliding, False, 1, id="compacts"),
        pytest.param(_sliding, True, 1, id="compacts-equal-answers"),
        pytest.param(_sliding, False, 2, id="compacts-killed-twice"),
        pytest.param(_copying, False, 2, id="copies-killed-twice"),
    ],
)
async def test_without_a_log_the_note_of_a_killed_retry_is_stored_once(
    mount: str, strategy: Any, alike: bool, kills: int
) -> None:
    thread = await _logless(mount, strategy, alike=alike)
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True, notes=[["a note"]])
    if kills == 2:
        await thread.turn("m3", source="again", killed=True, fails=True)
    if mount == "pruned":
        await StoredRunEvent.objects.all().adelete()

    await thread.turn("m4", source="m3" if kills == 2 else "again", notes=[])

    assert thread.told().count("a note") == 1


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("mount", ["steps-alone", "anonymous", "pruned"])
@pytest.mark.parametrize("keep", [1, 2, 3, 4])
async def test_without_a_log_a_note_is_stored_once_after_a_later_prompt_was_sent_again(
    mount: str, keep: int, killed: bool
) -> None:
    thread = await _logless(mount, lambda _keep: _copying(keep), alike=False)
    await thread.turn("m1", notes=[["a note", "another"]])
    await thread.turn("m2", source="m1", killed=killed)
    await thread.turn("again", source="m2", posted=[_user("m2", "m2")], notes=[])
    if mount == "pruned":
        await StoredRunEvent.objects.all().adelete()

    await thread.turn("m3", source="m2", notes=[])

    turn = ["m1", "call", "result", "a note", "another", "answer"]
    assert thread.short() == [*turn, "m2", "call", "result", "answer", "m3", "answer"]


@pytest.mark.parametrize("mount", ["steps-alone", "anonymous", "pruned"])
async def test_without_a_log_the_answer_of_another_branch_goes_where_a_compaction_left_a_note(
    mount: str,
) -> None:
    thread = await _logless(mount, lambda _keep: _copying(2), alike=False)
    await thread.turn("m1", notes=[["a note", "another"]])
    await thread.turn("m2", source="m1")
    await thread.turn("again", source="m1", posted=[_user("m1", "m1")], notes=[])
    other = thread.told()[-1]
    if mount == "pruned":
        await StoredRunEvent.objects.all().adelete()

    await thread.turn("m3", source="m2", notes=[])

    assert other not in thread.told()
    assert thread.short() == [
        *["m1", "a note", "another"],
        *["m2", "call", "result", "answer", "m3", "answer"],
    ]


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("mount", ["steps-alone", "anonymous", "pruned"])
@pytest.mark.parametrize(("strategy", "keep"), [(_summarizing, 5), (_copying, 2), (_copying, 5)])
async def test_without_a_log_a_prompt_sent_again_twice_after_a_compaction_keeps_the_turns_before_it(
    mount: str, strategy: Any, keep: int, killed: bool
) -> None:
    thread = await _logless(mount, lambda _keep: strategy(keep), alike=False)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    asked = [_user("m3", "m3")]
    await thread.turn("m3", source="m2", killed=killed, notes=[["a note"], []])
    await thread.turn("again", source="m3", posted=asked, killed=killed, notes=[])
    await thread.turn("third", source="again", posted=asked, killed=killed, notes=[])
    await thread.turn("m4", source="third", notes=[])
    if mount == "pruned":
        await StoredRunEvent.objects.all().adelete()

    await thread.turn("m5", source="third", notes=[])

    turns = [["m1", "answer"], ["m2", "answer"], ["m3", "answer"], ["m5", "answer"]]
    assert thread.short() == [said for turn in turns for said in turn]


@pytest.mark.parametrize(
    ("strategy", "notes"),
    [pytest.param(None, [], id="whole"), pytest.param(_sliding, [[]], id="its-call-kept")],
)
async def test_a_run_that_the_history_shows_to_be_in_the_thread_is_not_read(
    strategy: Any, notes: Any
) -> None:
    thread = await _retried(strategy, 7, alike=False)
    await thread.turn("m0", notes=[])
    await thread.turn("m1", source="m0", notes=notes)
    await thread.turn("m2", source="m1", killed=True)
    thread.runs.reads.clear()

    await thread.turn("m3", source="m2", notes=[])

    assert is_compacted(thread.seen[-2]) is (strategy is not None)
    assert thread.runs.reads == [("m2", None)]


@LOGS
async def test_a_killed_retry_that_noted_nothing_is_not_taken_for_a_saved_run(
    copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _retried(None)
    await thread.turn("m1", notes=[])
    await thread.retry("again", killed=True)

    await thread.turn("m3", source="again", notes=[])

    assert thread.short() == ["m1", "call", "result", "answer", "m3", "answer"]


@pytest.mark.parametrize("strategy", [_sliding, None])
async def test_a_note_is_stored_where_its_run_followed_one_that_failed_on_its_tools_result(
    strategy: Any,
) -> None:
    thread = await _retried(strategy, alike=False)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", fails=True)
    # Its prompt goes in one request with that result, which the thread holds.
    await thread.turn("m3", source="m2", **_unanswered())

    await thread.turn("m4", source="m3", notes=[])

    assert len(await thread.sent("m3")) == 1
    steps = ["call", "result"]
    assert thread.short()[2:] == ["m2", *steps, "m3", *steps, "a note", "m4", "answer"]
    assert _notes(thread.row) == await thread.sent("m3")


@pytest.mark.parametrize("notes", [[["a note"]], [["a note"], []]], ids=["last", "compacted"])
@pytest.mark.parametrize("ends", [False, True], ids=["resumed", "resumed-later"])
@_EACH
async def test_a_retry_after_a_run_that_failed_on_its_tools_result_keeps_its_note(
    strategy: Any, ends: bool, notes: Any
) -> None:
    thread = await _retried(strategy)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", fails=True)
    await thread.turn("m3", source="m2", notes=[])
    asked = [_user("m3", "m3")]
    await thread.turn("again", source="m2", posted=asked, killed=True, notes=notes)
    if ends:
        await thread.turn("m4", source="again", killed=True, notes=[])

    await thread.turn("m5", source="m4" if ends else "again", notes=[])

    assert len(await thread.sent("again")) == 1
    assert _notes(thread.row) == await thread.sent("again")


@pytest.mark.parametrize("prompts", [["one", "two"], ["one", "two", "three"]], ids=["two", "three"])
@pytest.mark.parametrize(
    ("strategy", "keep"),
    # With no strategy there is nothing for ``keep`` to change.
    [*product([_sliding, _summarizing, _copying], [1, 3]), (None, 1)],
)
async def test_prompts_posted_beside_the_retried_one_stay_in_the_thread(
    strategy: Any, keep: int, prompts: list[str]
) -> None:
    thread = await _retried(strategy, keep)
    posted = [_user(f"p{at}", said) for at, said in enumerate(prompts)]
    await thread.turn("first", posted=posted, notes=[])
    await thread.turn("again", source="first", posted=posted[-1:], killed=True, notes=[["a note"]])

    await thread.turn("next", source="again", posted=[_user("next", "next")], notes=[])

    turn = [*prompts, "call", "result", "a note", "answer", "next", "answer"]
    assert thread.short() == turn
