from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai_harness import step_persistence

from django_ag_ui.agent.unsaved_runs import unsaved_runs
from tests.agent.test_a_note_of_a_run_killed_before_its_save import (
    _DyingStepStore,
    _Frontier,
    _notes,
)
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _STRATEGIES,
    _ids,
    _KilledRuns,
    _sliding,
    _summarizing,
    _Thread,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _user,
    _user_named,
)
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)


class _LostRuns(_KilledRuns):
    """A run store whose worker can die at once: a run ``killed`` logs no error either."""

    async def append(self, run_id: str, events: Sequence[Any], *, request: Any) -> int | None:
        if self.killed:
            events = [event for event in events if event["type"] != "RUN_ERROR"]
        return await super().append(run_id, events, request=request)


class _Killed(_Thread):
    """A thread whose worker can die with a request unanswered: no step is saved after it."""

    def __init__(self, user: Any, strategy: Any, **options: Any) -> None:
        lost = _LostRuns()
        logs = {"run_store": lost, "step_store": self._steps_of}
        super().__init__(user, strategy, **{**logs, **options})
        self.runs = lost

    def _steps_of(self, request: Any) -> _DyingStepStore:
        self._steps = _DyingStepStore(request)
        return self._steps

    async def _stream(self, messages: Any, info: Any) -> Any:
        self._steps.gone = self._fails and not self._notes
        async for delta in super()._stream(messages, info):
            yield delta

    async def sent(self, run_id: str) -> list[tuple[str, Any]]:
        """The id of each delivery the client was sent in run ``run_id``, and what it holds."""
        entries = await self.runs.read(run_id, request=SimpleNamespace(user=self.user))
        return _notes([{**entry.event, "id": entry.event.get("messageId")} for entry in entries])

    def told(self) -> list[str]:
        """Each message of the thread in short, a delivery by what its tool said."""
        _assert_no_id_twice(self.row)
        return [
            " ".join(entry["content"] for entry in message["content"]["messages"])
            if message["role"] == "activity"
            else said
            for message, said in zip(self.row, _said(self.row), strict=True)
        ]


async def _killed(name: str, strategy: Any, **options: Any) -> _Killed:
    return _Killed(await _user_named(name), strategy, **options)


def _unanswered(notes: Any = (("a note",),)) -> dict[str, Any]:
    return {"killed": True, "fails": True, "notes": notes}


@LOGS
@_STRATEGIES
async def test_a_note_a_compaction_removed_is_stored_as_the_activity_it_streamed_as(
    strategy: Any, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _killed("compacted", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True, notes=[["a note"], []])

    await thread.turn("m3", source="m2", notes=[])

    sent = await thread.sent("m2")
    assert len(sent) == 1
    assert _notes(thread.row) == sent
    # The compaction took the call before the note as well, which only the thread's copy places.
    calls = ["call", "result", "a note"] if copied else ["a note"]
    rest = ["call", "result", "Answer 4.", "m3", "Answer 5."]
    assert thread.told()[2:] == ["m2", *calls, *rest]


@pytest.mark.parametrize("compacts", [True, False])
async def test_a_note_the_model_had_not_answered_is_stored_as_the_activity_it_streamed_as(
    compacts: bool,
) -> None:
    options = {} if compacts else {"capabilities": []}
    thread = await _killed("unanswered", _summarizing(), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", **_unanswered())

    await thread.turn("m3", source="m2", notes=[])

    sent = await thread.sent("m2")
    assert len(sent) == 1
    assert "a note" not in str(thread.seen[-1])
    assert _notes(thread.row) == sent
    assert thread.told()[2:] == ["m2", "call", "result", "a note", "m3", "Answer 4."]


async def test_a_note_of_a_threads_first_run_is_stored_where_the_model_had_not_answered() -> None:
    thread = await _killed("first", _sliding(), capabilities=[])
    await thread.turn("m1", **_unanswered())

    await thread.turn("m2", source="m1", notes=[])

    assert _notes(thread.row) == await thread.sent("m1")
    assert thread.told() == ["m1", "call", "result", "a note", "m2", "Answer 3."]


_NOTES = pytest.mark.parametrize(
    "notes",
    [
        pytest.param([["a note", "another"], []], id="two-from-one-call"),
        pytest.param([["a note"], ["another"]], id="one-from-each-call"),
        pytest.param([["a note"], ["a note"], []], id="the-same-from-two-calls"),
        pytest.param([[], ["a note"], ["m2"]], id="one-that-reads-like-the-prompt"),
    ],
)


@pytest.mark.parametrize("keep", [1, 2, 3])
@_NOTES
@_STRATEGIES
async def test_the_notes_of_a_killed_run_are_stored_where_a_saved_run_stores_them(
    strategy: Any, notes: Any, keep: int
) -> None:
    told = []
    for killed in (False, True):
        thread = await _killed(f"killed-{killed}", strategy(keep))
        await thread.turn("m1", notes=[])
        await thread.turn("m2", source="m1", killed=killed, notes=notes)
        await thread.turn("m3", source="m2", notes=[])
        assert _notes(thread.row) == await thread.sent("m2")
        told.append(thread.told())
    saved, unsaved = told
    # What a compaction took of the unsaved run besides is not stored.
    left = iter(saved)
    assert all(message in left for message in unsaved)
    assert _ids(thread) == ["m1", "m2", "m3"]


@pytest.mark.parametrize("lost", ["compacted", "unanswered"])
async def test_a_note_is_stored_once_by_the_resumes_that_follow(lost: str) -> None:
    thread = await _killed("followed", _sliding())
    await thread.turn("m1", notes=[])
    how = _unanswered() if lost == "unanswered" else {"killed": True, "notes": [["a note"], []]}
    await thread.turn("m2", source="m1", **how)
    await thread.turn("m3", source="m2", notes=[])
    stored = thread.row

    await thread.turn("m4", source="m3", notes=[])
    assert thread.row[: len(stored)] == stored
    await thread.turn("m5", source="m2", notes=[])

    assert thread.told().count("a note") == 1
    assert _notes(thread.row) == await thread.sent("m2")


@_STRATEGIES
async def test_the_notes_of_a_run_killed_twice_are_each_stored_in_their_own_turn(
    strategy: Any,
) -> None:
    thread = await _killed("unlucky", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True, notes=[["a note"], []])
    await thread.turn("m3", source="m2", **_unanswered([["a second"], ["a third"]]))

    await thread.turn("m4", source="m3", notes=[])

    told = thread.told()
    asked = [told.index(name) for name in ("m2", "m3", "m4")]
    assert asked[0] < told.index("a note") < asked[1]
    assert asked[1] < told.index("a second") < told.index("a third") < asked[2]
    assert _notes(thread.row) == [*await thread.sent("m2"), *await thread.sent("m3")]


@pytest.mark.parametrize("options", [{}, {"capabilities": []}], ids=["compacts", "whole"])
async def test_a_note_follows_its_result_where_the_next_run_was_killed_too(
    options: Any,
) -> None:
    # The second run's prompt is joined to the result, in one request.
    thread = await _killed("joined", _sliding(4), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", **_unanswered())
    await thread.turn("m3", source="m2", **_unanswered([["a second"]]))

    await thread.turn("m4", source="m3", notes=[])

    steps = ["m2", "call", "result", "a note", "m3", "call", "result", "a second"]
    assert thread.told()[2:-1] == [*steps, "m4"]


async def test_the_log_of_a_thread_never_saved_nor_compacted_gives_every_killed_run() -> None:
    thread = await _killed("unstored", _sliding(), capabilities=[])
    await thread.turn("m1", killed=True, notes=[])
    await thread.turn("m2", source="m1", **_unanswered())
    owner: Any = SimpleNamespace(user=thread.user)

    found = await unsaved_runs(
        thread.runs,
        DefaultStepStore(owner),
        "m2",
        history=[ModelResponse(parts=[TextPart("Answer 1.")], run_id="m1")],
        row=None,
        thread_id="t1",
        request=owner,
    )

    assert [run.run_id for run in found] == ["m1", "m2"]


async def test_an_unanswered_note_a_frontier_snapshot_holds_is_stored_as_the_activity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The snapshot has the note before it is marked, as a prompt with no id.
    monkeypatch.setattr(step_persistence, "StepPersistence", _Frontier)
    thread = await _killed("frontier", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", **_unanswered())

    await thread.turn("m3", source="m2", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3"]
    assert _notes(thread.row) == await thread.sent("m2")
    assert thread.told()[2:] == ["m2", "call", "result", "a note", "m3", "Answer 4."]


async def test_a_prompt_asked_again_from_before_the_killed_run_leaves_its_note_out() -> None:
    thread = await _killed("again", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", **_unanswered())

    await thread.turn("m2-again", source="m1", posted=[_user("m2", "m2")], notes=[])

    # A run of its own, from before the killed one, which the thread then holds nothing of.
    assert thread.told()[2:] == ["m2", "Answer 4."]


@pytest.mark.parametrize("lost", ["compacted", "unanswered"])
async def test_without_a_run_store_such_a_note_is_not_stored(lost: str) -> None:
    thread = await _killed("unlogged", _sliding(), run_store=None)
    await thread.turn("m1", notes=[])
    how = _unanswered() if lost == "unanswered" else {"killed": True, "notes": [["a note"], []]}
    await thread.turn("m2", source="m1", **how)

    await thread.turn("m3", source="m2", notes=[])

    assert _notes(thread.row) == []
