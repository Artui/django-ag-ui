from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import RunContext

from tests.agent.test_a_note_of_a_run_killed_before_its_save import _notes
from tests.agent.test_a_note_the_log_of_a_killed_run_holds import _Killed, _killed, _unanswered
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _asked, _sliding
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_FIRST, _FIRST_EDIT = _user("m1", "m1"), _user("m1", "m1 edited")
_EDIT, _NEW, _OTHER = _user("m2", "m2 edited"), _user("m3", "new"), _user("m5", "m5")
_NEW_EDIT, _SAME = _user("m3", "new edited"), _user("m2", "m2")


async def _posted(
    posts: list[list[dict[str, Any]]], keep: int | None, *, killed: bool = True, **script: Any
) -> _Killed:
    """A thread of two turns and a run for each of ``posts``, whose tool says ``note <run>``."""
    options = {"capabilities": []} if keep is None else {}
    thread = await _killed(f"typist-{killed}", _sliding(keep or 1), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    source = "m2"
    for at, posted in enumerate(posts):
        notes = [[f"note {at}"], *([] if script.get("fails") else [[]])]
        options = {"killed": killed, "notes": notes, **script}
        await thread.turn(f"r{at}", source=source, posted=posted, **options)
        source = f"r{at}"
    return thread


@pytest.mark.parametrize("keep", [1, 3, None])
@pytest.mark.parametrize(
    ("posts", "said"),
    [
        ([[_NEW], [_NEW_EDIT, _OTHER]], ["new edited", "m5"]),
        ([[_NEW, _OTHER], [_user("m5", "m5 edited")]], ["new", "m5 edited"]),
        ([[_NEW], [_NEW]], ["new"]),
        ([[_NEW, _OTHER], [_OTHER]], ["new", "m5"]),
        ([[_NEW], [_OTHER], [_NEW]], ["new"]),
    ],
    ids=["edited", "the-last-edited", "again", "the-last-again", "from-two-runs-ago"],
)
async def test_a_note_of_a_run_whose_prompt_was_sent_again_is_not_stored(
    posts: Any, said: list[str], keep: int | None
) -> None:
    thread = await _posted(posts, keep)

    await thread.turn("m4", source=f"r{len(posts) - 1}", notes=[])

    assert [text for _, text in _asked(thread)] == ["m1", "m2", *said, "m4"]
    assert _notes(thread.row) == await thread.sent(f"r{len(posts) - 1}")


@pytest.mark.parametrize("posted", [[_SAME], [_EDIT], [_EDIT, _OTHER]])
async def test_a_stored_prompt_sent_to_the_next_killed_run_drops_the_note(posted: Any) -> None:
    told = []
    for killed in (False, True):
        thread = await _posted([[_NEW], posted], None, killed=killed)
        await thread.turn("m4", source="r1", notes=[])
        told.append(thread.told())

    assert told[0] == told[1]
    assert "new" not in told[1]
    assert _notes(thread.row) == await thread.sent("r1")


@pytest.mark.parametrize("notes", [[["a note"], []], [[], []]], ids=["note", "none"])
@pytest.mark.parametrize("posted", [[_FIRST_EDIT], [_FIRST_EDIT, _OTHER], [_FIRST]])
async def test_a_prompt_sent_again_in_a_thread_never_saved_is_stored_as_a_saved_one(
    posted: Any, notes: Any
) -> None:
    told = []
    for killed in (False, True):
        thread = await _killed(f"first-{killed}", _sliding(), capabilities=[])
        await thread.turn("m1", killed=killed, notes=notes)
        await thread.turn("r1", source="m1", posted=posted, killed=killed, notes=[])
        await thread.turn("m4", source="r1", notes=[])
        told.append(thread.told())

    said = [message["content"] for message in posted]
    assert told == [[*said, "Answer 4.", "m4", "Answer 5."]] * 2


async def test_a_run_before_a_stored_prompt_sent_again_loses_its_note() -> None:
    # The first run asked m1 ahead of a new prompt, so the thread still holds a prompt of it.
    thread = await _posted([[_FIRST, _NEW], [_SAME]], None)

    await thread.turn("m4", source="r1", notes=[])

    assert _notes(thread.row) == await thread.sent("r1")


async def test_a_run_before_a_new_prompt_sent_again_keeps_its_note() -> None:
    thread = await _posted([[_NEW], [_OTHER], [_OTHER]], 1)

    await thread.turn("m4", source="r2", notes=[])

    assert _notes(thread.row) == [*await thread.sent("r0"), *await thread.sent("r2")]


async def test_what_the_last_run_still_read_of_a_run_without_a_prompt_stays() -> None:
    # A compaction dropped the prompt sent again, so the last run goes on after what is left.
    thread = await _killed("promptless", _sliding(3))
    await thread.turn("m1", notes=[])
    await thread.turn("r0", source="m1", posted=[_NEW], **_unanswered())
    await thread.turn("r1", source="r0", posted=[], killed=True, notes=[["note 1"], []])
    await thread.turn("r2", source="r1", posted=[_NEW], killed=True, notes=[])

    await thread.turn("m4", source="r2", notes=[])

    steps = ["call", "result", "note 1", "call", "result", "Answer 6."]
    assert thread.told()[2:] == [*steps, "new", "Answer 7.", "m4", "Answer 8."]


async def test_a_run_a_later_one_goes_on_after_keeps_its_note() -> None:
    told = []
    for killed in (False, True):
        thread = await _posted([[_NEW], [_NEW, _OTHER]], None, killed=killed)
        await thread.turn("m4", source="r1", notes=[])
        told.append(thread.told())

    assert told[0] == told[1]
    assert told[1].index("note 0") < told[1].index("m5") < told[1].index("note 1")


@pytest.mark.parametrize("posted", [[_NEW_EDIT, _OTHER], [_EDIT, _OTHER]], ids=["own", "stored"])
async def test_an_edit_the_resume_posts_ahead_of_a_new_prompt_drops_the_note(posted: Any) -> None:
    told = []
    for killed in (False, True):
        thread = await _posted([[_NEW]], None, killed=killed)
        await thread.turn("m5", source="r0", posted=posted, notes=[])
        told.append(thread.told())

    assert told[0] == told[1]
    assert "note 0" not in told[1]


@pytest.mark.parametrize("keep", [3, None])
@pytest.mark.parametrize("posted", [[_EDIT], [_EDIT, _NEW]], ids=["alone", "then-new"])
async def test_an_unanswered_run_that_edited_a_prompt_keeps_its_result_and_its_note(
    posted: Any, keep: int | None
) -> None:
    thread = await _posted([posted], keep, fails=True)

    await thread.turn("m4", source="r0", notes=[])

    said = [message["content"] for message in posted]
    steps = ["call", "result", "note 0", "m4", "Answer 5."]
    assert thread.told() == ["m1", "Answer 1.", *said, *steps]


class _Idle(_Killed):
    """A thread whose tool's notes reach the model after its answer, on which it is killed."""

    def _look(self, ctx: RunContext[Any]) -> str:
        for note in self._notes.pop(0):
            ctx.enqueue(note, priority="when_idle")
        return "ok"

    async def _stream(self, messages: Any, info: Any) -> Any:
        self._steps.gone = self._fails and "a note" in str(messages[-1])
        if self._steps.gone:
            raise RuntimeError("provider down")
        fails, self._fails = self._fails, False
        async for delta in super()._stream(messages, info):
            yield delta
        self._fails = fails


@pytest.mark.parametrize("options", [{}, {"capabilities": []}], ids=["compacts", "whole"])
async def test_a_note_after_an_answer_is_stored_by_each_resume_of_its_run(options: Any) -> None:
    thread = _Idle(await _user_named("idle"), _sliding(3), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", **_unanswered())
    await thread.turn("m3", source="m2", notes=[])
    told = ["m1", "Answer 1.", "m2", "call", "result", "Answer 3.", "a note"]
    assert thread.told() == [*told, "m3", "Answer 4."]

    await thread.turn("m4", source="m2", notes=[])

    assert thread.told() == [*told, "m4", "Answer 5."]
    assert _notes(thread.row) == await thread.sent("m2")
