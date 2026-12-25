from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.models.function import DeltaToolCall

from django_ag_ui.agent import django_agui_view
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.unsaved_runs import unsaved_runs
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_prompt_edited_in_a_run_killed_before_its_save import _KEEPS, _two_turns
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _INLINE,
    _STRATEGIES,
    _asked,
    _copying,
    _sliding,
    _Thread,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_agui_view import _drain, _post, _registry
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _row,
    _user,
    _user_named,
)

pytestmark = pytest.mark.django_db(transaction=True)

_CALLS = pytest.mark.parametrize("notes", [[], [()]], ids=["answers", "calls-a-tool"])
_ENDS = pytest.mark.parametrize(
    "script",
    [{"notes": []}, {"notes": [()]}, {"notes": [], "fails": True}],
    ids=["answered", "called-a-tool", "unanswered"],
)
_EDIT, _SAME, _NEW = _user("m2", "m2 edited"), _user("m2", "m2"), _user("m3", "new")


async def _posted_together(
    posts: list[list[dict[str, Any]]],
    strategy: Any = _sliding,
    keep: int | None = 1,
    **script: Any,
) -> list[_Thread]:
    """Two threads whose third run on were sent ``posts``, and were killed in one of them."""
    threads = []
    for killed in (False, True):
        thread = await _two_turns(f"typist-{killed}", strategy, keep)
        source = "m2"
        for at, posted in enumerate(posts):
            await thread.turn(f"r{at}", source=source, posted=posted, killed=killed, **script)
            source = f"r{at}"
        await thread.turn("m4", source=source, notes=[])
        threads.append(thread)
    return threads


@_KEEPS
@_STRATEGIES
@_ENDS
@pytest.mark.parametrize(
    ("posted", "said"),
    [
        ([_EDIT, _NEW], [("m2", "m2 edited"), ("m3", "new")]),
        ([_SAME, _NEW], [("m2", "m2"), ("m3", "new")]),
        # A prompt asked again last goes after the new one that was posted ahead of it.
        ([_NEW, _SAME], [("m3", "new"), ("m2", "m2")]),
        ([_NEW, _EDIT], [("m3", "new"), ("m2", "m2 edited")]),
    ],
    ids=["edit-then-new", "same-then-new", "new-then-same", "new-then-edit"],
)
async def test_each_prompt_is_stored_once_under_its_id_as_it_was_sent(
    posted: Any, said: Any, strategy: Any, keep: int | None, script: Any
) -> None:
    saved, killed = await _posted_together([posted], strategy, keep, **script)

    assert _asked(killed) == [("m1", "m1"), *said, ("m4", "m4")]
    assert _shape(killed.row) == _shape(saved.row)


@_KEEPS
@_STRATEGIES
async def test_a_whole_thread_posted_with_an_edit_and_a_new_prompt_is_stored_so(
    strategy: Any, keep: int | None
) -> None:
    thread = await _two_turns("whole", strategy, keep)
    await thread.turn("m3", posted=[*thread.row[:2], _EDIT, _NEW], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    said = [("m1", "m1"), ("m2", "m2 edited"), ("m3", "new"), ("m4", "m4")]
    assert _asked(thread) == said


@pytest.mark.parametrize("keep", [1, 3])
@pytest.mark.parametrize("strategy", [_sliding, _copying])
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])
@pytest.mark.parametrize(
    "posts",
    [
        [[_NEW], [_user("m3", "new edited"), _user("m5", "m5")]],
        [[_EDIT, _NEW], [_NEW]],
        [[_NEW, _SAME], [_user("m5", "m5")]],
        [[_NEW, _SAME], [_user("m5", "m5"), _EDIT]],
        [[_SAME], [_NEW, _SAME]],
        [[_EDIT, _NEW], [_user("m2", "m2 twice"), _user("m5", "m5")]],
    ],
    ids=[
        "new-edited",
        "new-again",
        "new-after",
        "last-edited",
        "after-a-repeat",
        "edited-twice",
    ],
)
async def test_two_killed_runs_store_the_prompts_two_saved_runs_store(
    posts: Any, strategy: Any, keep: int, fails: bool
) -> None:
    saved, killed = await _posted_together(posts, strategy, keep, notes=[], fails=fails)

    assert _asked(killed) == _asked(saved)
    assert _said(killed.row)[:2] == ["m1", "Answer 1."]


@pytest.mark.parametrize("keep", [1, 3])
@pytest.mark.parametrize("strategy", [_sliding, _copying])
async def test_a_new_prompt_stays_when_the_stored_one_after_it_is_asked_again(
    strategy: Any, keep: int
) -> None:
    saved, killed = await _posted_together([[_NEW, _SAME], [_SAME]], strategy, keep, notes=[])

    names = [("m1", "m1"), ("m3", "new"), ("m2", "m2"), ("m4", "m4")]
    assert _asked(killed) == _asked(saved) == names


async def test_a_copy_of_a_prompt_from_before_its_edit_is_not_stored() -> None:
    saved, killed = await _posted_together([[_EDIT, _NEW], [_NEW]], _copying, 5)

    assert _asked(killed) == _asked(saved)


@pytest.mark.parametrize("keep", [3, None])
@pytest.mark.parametrize("posted", [[("m3", _INLINE), ("m2", "m2")], [("m3", _INLINE), ("m5", "")]])
async def test_a_file_sent_with_a_joined_prompt_is_kept(posted: Any, keep: int | None) -> None:
    messages = [{**_user(name, ""), "content": content or name} for name, content in posted]
    saved, killed = await _posted_together([messages], keep=keep, notes=[])

    assert _asked(killed) == _asked(saved)
    assert ("m3", _INLINE) in _asked(killed)


@pytest.mark.parametrize("keep", [1, 3])
@_STRATEGIES
@_CALLS
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "failed"])
@pytest.mark.parametrize(
    "posted", [[_EDIT, _NEW], [_SAME, _NEW], [_NEW, _SAME], [_NEW, _EDIT], [_SAME], [_EDIT]]
)
async def test_a_resume_of_a_saved_run_reads_no_log(
    posted: Any, strategy: Any, keep: int, notes: Any, fails: bool
) -> None:
    thread = await _two_turns("counted", strategy, keep)
    await thread.turn("m3", source="m2", posted=posted, notes=notes, fails=fails)

    await thread.turn("m4", source="m3", notes=[])

    assert _asked(thread)[-1] == ("m4", "m4")
    assert thread.runs.reads == []


async def test_a_thread_already_stored_with_a_made_up_id_is_not_changed() -> None:
    thread = await _two_turns("damaged", keep=50)
    await thread.turn("m3", source="m2", posted=[_EDIT, _NEW], notes=[])
    # As a release before this one stored it, after a kill.
    stored = [{**m, "content": "m2"} if m["id"] == "m2" else m for m in _row(thread.store)]
    at = [message["id"] for message in stored].index("m3")
    stored.insert(at, _user("made-up", "m2 edited"))
    thread.store.rows["t1"] = replace(thread.store.rows["t1"], messages=stored)

    await thread.turn("m4", source="m3", notes=[])

    assert thread.row[: len(stored)] == stored


@pytest.mark.parametrize("keep", [1, 3, None])
async def test_a_prompt_never_takes_the_metadata_of_the_one_it_was_joined_to(
    keep: int | None,
) -> None:
    last = {**_NEW, "metadata": {"host": "of m3"}}

    _, killed = await _posted_together([[_user("m5", "m5"), last]], keep=keep, notes=[])

    carried = {m["id"]: m.get("metadata") for m in killed.row if m["role"] == "user"}
    assert carried["m5"] is None
    assert carried["m3"] == {"host": "of m3"}


_FIRST_EDIT = _user("m1", "m1 edited")


@_KEEPS
@_STRATEGIES
@pytest.mark.parametrize(
    ("posts", "said"),
    [
        ([[_FIRST_EDIT, _NEW]], ["m1 edited", "new"]),
        ([[_user("m1", "m1"), _EDIT, _NEW]], ["m1", "Answer 1.", "m2 edited", "new"]),
        ([[_FIRST_EDIT, _SAME, _NEW]], ["m1 edited", "m2", "new"]),
        ([[_SAME, _FIRST_EDIT, _NEW]], ["m2", "m1 edited", "new"]),
        ([[_SAME, _NEW]], ["m1", "Answer 1.", "m2", "Answer 2.", "new"]),
        ([[_user("m1", "m1"), _NEW]], ["m1", "Answer 1.", "m2", "Answer 2.", "new"]),
        ([[_FIRST_EDIT, _NEW], [_user("m3", "new edited")]], ["m1 edited", "new edited"]),
        ([[_EDIT, _NEW], [_FIRST_EDIT, _user("m5", "m5")]], ["m1 edited", "m5"]),
        (
            [[_NEW], [_user("m3", "new edited"), _user("m5", "m5")]],
            ["m1", "Answer 1.", "m2", "Answer 2.", "new edited", "m5"],
        ),
        ([[_EDIT, _FIRST_EDIT, _NEW]], ["m2 edited", "m1 edited", "new"]),
        (
            [[_NEW], [_user("m5", "m5")], [_user("m5", "m5 edited"), _user("m6", "m6")]],
            ["m1", "Answer 1.", "m2", "Answer 2.", "new", "Answer 3.", "m5 edited", "m6"],
        ),
    ],
    ids=[
        "the-first",
        "the-second",
        "the-first-then-a-stored-one",
        "the-first-after-a-stored-one",
        "none",
        "none-of-an-earlier-one",
        "then-the-new-one-alone",
        "twice",
        "one-of-another-run",
        "both-the-later-one-first",
        "the-last-of-three-runs",
    ],
)
async def test_an_edited_prompt_posted_before_a_new_one_cuts_the_thread_at_it(
    posts: Any, said: list[str], strategy: Any, keep: int | None
) -> None:
    saved, killed = await _posted_together(posts, strategy, keep, notes=[])

    answers = [f"Answer {len(posts) + 2}.", "m4", f"Answer {len(posts) + 3}."]
    assert _said(saved.row) == [*said, *answers]
    assert _said(killed.row) == [*said, *answers]
    assert _asked(killed) == _asked(saved)


@_STRATEGIES
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])
async def test_an_old_answer_a_compaction_kept_without_its_edited_prompt_is_not_stored(
    fails: bool, strategy: Any
) -> None:
    script = {"notes": [()], "fails": fails}
    saved, killed = await _posted_together([[_EDIT, _NEW]], strategy, 4, **script)

    assert "Answer 2." not in _said(killed.row)
    assert _said(killed.row) == _said(saved.row)


async def test_an_edit_sent_to_a_killed_run_of_an_earlier_turn_is_stored_as_a_saved_one() -> None:
    rows = []
    for killed in (False, True):
        thread = await _two_turns(f"editor-{killed}", keep=None)
        await thread.turn("m3", source="m2", posted=[_NEW, _SAME], notes=[], fails=True)
        posted = [_user("m1", "m1"), _EDIT, _user("m4", "m4")]
        await thread.turn("m4", source="m1", posted=posted, notes=[], killed=killed)
        await thread.turn("m5", source="m4", notes=[])
        rows.append(_said(thread.row))

    said = ["m1", "Answer 1.", "m2 edited", "m4", "Answer 4.", "m5", "Answer 5."]
    assert rows == [said, said]


@pytest.mark.parametrize("keep", [1, 3, None])
async def test_a_prompt_ahead_of_the_one_a_killed_run_edited_keeps_its_place(
    keep: int | None,
) -> None:
    thread = await _two_turns("editor", keep=keep)
    await thread.turn("m3", source="m2", posted=[_EDIT, _NEW], notes=[()], killed=True)

    posted = [_user("m1", "m1"), _user("m4", "m4")]
    await thread.turn("m4", source="m3", posted=posted, notes=[])

    said = ["m1", "Answer 1.", "m2 edited", "new", "call", "result", "Answer 4."]
    assert _said(thread.row) == [*said, "m4", "Answer 5."]


@pytest.mark.parametrize("keep", [1, 3, None])
async def test_a_saved_run_edits_the_prompt_of_a_killed_one(keep: int | None) -> None:
    thread = await _two_turns("editor", keep=keep)
    await thread.turn("m3", source="m2", notes=[], killed=True)

    posted = [_user("m3", "m3 edited"), _user("m4", "m4")]
    await thread.turn("m4", source="m3", posted=posted, notes=[])

    said = ["m1", "Answer 1.", "m2", "Answer 2.", "m3 edited", "m4", "Answer 4."]
    assert _said(thread.row) == said


@pytest.mark.parametrize(("keep", "notes"), [(1, []), (3, []), (3, [()]), (None, []), (None, [()])])
async def test_what_a_saved_edit_removed_stays_out_after_a_killed_run(
    notes: Any, keep: int | None
) -> None:
    thread = await _two_turns("editor", keep=keep)
    await thread.turn("m3", source="m2", posted=[_FIRST_EDIT, _NEW], notes=notes)

    await thread.turn("m5", source="m3", posted=[_NEW], notes=[], killed=True)
    await thread.turn("m4", source="m5", notes=[])

    assert _said(thread.row)[:2] == ["m1 edited", "new"]
    assert [m["role"] for m in thread.row] == ["user", "user", "assistant", "user", "assistant"]


@_KEEPS
@_STRATEGIES
@pytest.mark.parametrize(
    ("failed", "said"),
    [
        ([_SAME, _user("m0", "m0")], ["m1", "Answer 1.", "m2", "Answer 2.", "m0"]),
        ([_FIRST_EDIT, _EDIT, _user("m0", "m0")], ["m1 edited", "m2 edited", "m0"]),
        ([_FIRST_EDIT, _SAME, _user("m0", "m0")], ["m1 edited", "m2", "m0"]),
    ],
    ids=["none-edited", "both-edited", "one-edited"],
)
async def test_a_prompt_is_stored_once_where_the_failed_run_before_the_killed_one_was_saved(
    failed: Any, said: list[str], strategy: Any, keep: int | None
) -> None:
    rows = []
    for killed in (False, True):
        thread = await _two_turns(f"poster-{killed}", strategy, keep)
        await thread.turn("m0", source="m2", posted=failed, notes=[], fails=True)
        await thread.turn("m3", source="m0", notes=[], killed=killed)
        await thread.turn("m4", source="m3", notes=[])
        rows.append(_said(thread.row))

    stored = [*said, "m3", "Answer 4.", "m4", "Answer 5."]
    assert rows == [stored, stored]


async def test_a_saved_run_whose_prompts_were_joined_to_the_next_is_not_taken_for_a_cut_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found: list[Any] = []

    async def spy(*args: Any, **options: Any) -> Any:
        found.append(await unsaved_runs(*args, **options))
        return found[-1]

    monkeypatch.setattr(django_agui_view, "unsaved_runs", spy)
    thread = await _two_turns("poster", keep=None)
    await thread.turn("m0", source="m2", notes=[], fails=True)
    await thread.turn("m3", source="m0", notes=[], killed=True)
    await thread.turn("m4", source="m3", notes=[])

    assert [run.run_id for run in found[-1]] == ["m3"]


_RESULT = {"id": "blue-1", "role": "tool", "toolCallId": "c-ask", "content": "blue"}


def _ask() -> str:
    raise CallDeferred(kind="question")


def _held(ctx: RunContext[Any]) -> str:
    if not ctx.tool_call_approved:
        raise ApprovalRequired
    return "done"


_held.__name__ = "_ask"


class _Asker(_Thread):
    """A thread whose second run asks the person a question and waits for the answer."""

    def __init__(self, user: Any, keep: int | None, ask: Any = _ask) -> None:
        super().__init__(user, _sliding(keep or 1))
        self._asks = False
        options = {**self.options, "toolsets": [FunctionToolset([self._look, ask])]}
        if keep is None:
            options["capabilities"] = []
        self._view = DjangoAGUIView(_registry(), **options, get_user=lambda _request: user)

    async def _stream(self, messages: Any, info: Any) -> Any:
        if self._asks:
            self._asks = False
            self.seen.append(list(messages))
            yield {0: DeltaToolCall("_ask", "{}", tool_call_id="c-ask")}
            return
        async for delta in super()._stream(messages, info):
            yield delta

    async def waits(self) -> None:
        await self.turn("m1", notes=[])
        self._asks = True
        await self.turn("m2", source="m1", notes=[])

    async def answered(self, posted: list[dict[str, Any]], **script: Any) -> None:
        await self.waits()
        await self.turn("m3", source="m2", posted=posted, **script)
        await self.turn("m4", source="m3", notes=[])


@pytest.mark.parametrize("keep", [1, 3, None])
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize(
    ("posted", "said"),
    [
        ([_FIRST_EDIT, _RESULT, _NEW], ["m1 edited", "Answer 1.", "m2", "call", "result", "new"]),
        ([_FIRST_EDIT, _NEW, _RESULT], ["m1 edited", "Answer 1.", "m2", "call", "new", "result"]),
        ([_FIRST_EDIT, _RESULT], ["m1 edited", "Answer 1.", "m2", "call", "result"]),
        ([_EDIT, _RESULT, _NEW], ["m1", "Answer 1.", "m2 edited", "call", "result", "new"]),
        ([_SAME, _RESULT, _NEW], ["m1", "Answer 1.", "m2", "call", "result", "new"]),
        ([_RESULT, _EDIT], ["m1", "Answer 1.", "m2 edited"]),
    ],
    ids=["then-new", "new-then", "alone", "of-the-call", "unedited", "asked-again"],
)
async def test_a_prompt_edited_beside_a_result_keeps_the_call_it_answers(
    posted: Any, said: list[str], killed: bool, keep: int | None
) -> None:
    asker = _Asker(await _user_named("asker"), keep)

    await asker.answered(posted, notes=[], killed=killed)

    assert _said(asker.row) == [*said, "Answer 3.", "m4", "Answer 4."]
    _assert_no_id_twice(asker.row)


@pytest.mark.parametrize("posted", [[_FIRST_EDIT, _RESULT, _NEW], [_FIRST_EDIT, _RESULT]])
async def test_the_answered_call_stays_after_a_compaction_dropped_its_result(posted: Any) -> None:
    asker = _Asker(await _user_named("asker"), 1)

    await asker.answered(posted, notes=[()], killed=True)

    assert "blue" not in str(asker.seen[-1])
    assert _said(asker.row)[:4] == ["m1 edited", "Answer 1.", "m2", "call"]


async def test_an_edit_after_an_answer_cuts_the_call_in_a_compacted_killed_run_too() -> None:
    asker = _Asker(await _user_named("asker"), 3)

    await asker.answered([_RESULT, _EDIT], notes=[()], killed=True)

    said = ["m1", "Answer 1.", "m2 edited", "call", "result", "Answer 4.", "m4", "Answer 5."]
    assert _said(asker.row) == said


async def test_an_edit_stored_in_its_place_is_no_edit_when_it_is_posted_again() -> None:
    asker = _Asker(await _user_named("asker"), None)
    await asker.answered([_FIRST_EDIT, _RESULT], notes=[])
    before = asker.row

    await asker.turn("m5", source="m4", posted=[_FIRST_EDIT, _user("m5", "m5")], notes=[])

    assert asker.row[: len(before)] == before
    assert _said(asker.row[len(before) :]) == ["m5", "Answer 5."]


async def test_a_prompt_edited_beside_an_approval_keeps_the_call_it_answers() -> None:
    asker = _Asker(await _user_named("asker"), None, _held)
    await asker.waits()
    approval = {"interruptId": "int-c-ask", "status": "resolved", "payload": {"approved": True}}
    body = json.loads(_body([_FIRST_EDIT, _NEW], run_id="m3"))
    asker.begins(notes=[])

    answer = await asker._view(
        _post(json.dumps({**body, "resume": [approval]}).encode()), resume_from="m2"
    )
    await _drain(answer)

    said = ["m1 edited", "Answer 1.", "m2", "call", "new", "result", "Answer 3."]
    assert _said(asker.row) == said


async def test_notes_of_a_killed_run_that_edited_a_prompt_are_stored() -> None:
    script = {"notes": [["a note", "another"]]}
    saved, killed = await _posted_together([[_EDIT, _NEW]], keep=None, **script)

    assert "a note" in str(killed.row)
    assert _shape(killed.row) == _shape(saved.row)
