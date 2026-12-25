from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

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
from tests.agent.test_resumed_history_through_the_view import _row, _user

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
