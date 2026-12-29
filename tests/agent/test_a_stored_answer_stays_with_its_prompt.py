from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_resumed_thread_keeps_what_it_held import _KILLED, _LOGS, _Story, _story
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _captioned, _run
from tests.agent.test_resumed_history_through_the_view import _row
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)

_SAVED = [("r0", None, "u1", "A1"), ("r1", "r0", "u3", "A2")]


def _said(name: str, content: Any) -> dict[str, Any]:
    role = "user" if name.startswith("u") else "assistant"
    return {"id": name, "role": role, "content": content}


async def _killed(story: _Story, run: str, script: str, *posted: dict[str, Any]) -> None:
    """A run that was sent the whole thread, and did not save."""
    story._left = script.split()
    story.store.killed = story._runs.killed = True
    await _run(story._view, run, *posted)


async def _edited(script: str, keep: int | None, edit: Any = "u3 edited") -> _Story:
    """A killed run edits u3, a second one is sent the whole thread and u5."""
    story = await _story(_SAVED, keep=keep)
    thread = [_said("u1", "u1"), _said("a1", "A1"), _said("u3", edit)]
    await _killed(story, "r2", "A3", *thread)
    await _killed(story, "r3", script, *thread, _said("a3", "A3"), _said("u5", "u5"))
    return story


@pytest.mark.parametrize(
    ("script", "steps"),
    [("note FAIL", "note"), ("send FAIL", "send +more +again"), ("note note FAIL", "note note")],
)
async def test_an_edited_prompt_shows_its_own_answer_after_a_killed_tool_call(
    script: str, steps: str
) -> None:
    story = await _edited(script, None)

    await story.turn("r4", "r3", "u6", "A5")

    assert story.told() == f"u1 A1 u3* A3 u5 {steps} u6 A5"


async def test_an_edited_prompt_shows_its_own_answer_where_the_failed_prompt_is_retried() -> None:
    story = await _edited("note FAIL", None)

    await story.turn("r4", "r3", "u5", "A5")

    assert story.told() == "u1 A1 u3* A3 u5 A5"


@LOGS
@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize(("script", "steps"), [("note FAIL", "note"), ("A4", "A4")])
async def test_a_prompt_whose_edit_a_compaction_lost_is_stored_as_edited_with_its_answer(
    script: str, steps: str, keep: int, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    story = await _edited(script, keep)

    await story.turn("r4", "r3", "u6", "A5")

    # An older log tells no edit, so its answer comes after the old one if the model read it.
    turn = "u3* A3" if copied else "u3 A2" if keep == 1 else "u3 A2 A3"
    assert story.told() == f"u1 A1 {turn} u5 {steps} u6 A5"


@pytest.mark.parametrize("keep", [1, 2])
async def test_an_answer_stays_where_its_prompt_is_stored_without_its_image(keep: int) -> None:
    story = await _story(_SAVED, keep=keep)
    thread = [_said("u1", "u1"), _said("a1", "A1"), _said("u3", _captioned("u3 edited"))]
    await _killed(story, "r2", "send A3", *thread)
    await story.turn("r3", "r2", "u6", "A4")

    await story.turn("r4", "r3", "u8", "A5", killed=True)
    await story.turn("r5", "r4", "u9", "A6")

    assert story.told() == "u1 A1 u3! send +more +again A3 u6 A4 u8 A5 u9 A6"


@pytest.mark.parametrize("keep", [None, 2, 4])
async def test_an_edit_that_only_adds_an_image_drops_the_old_answer(keep: int | None) -> None:
    story = await _story(_SAVED, keep=keep)
    edit = _said("u3", _captioned("u3"))
    story._left, story.store.killed, story._runs.killed = ["A3"], True, True
    await _run(story._view, "r2", edit, source="r1")
    await story.turn("r3", "r2", "u6", "A4", killed=True)

    await story.turn("r4", "r3", "u8", "A5")

    answers = [m["content"] for m in _row(story.store) if m["role"] == "assistant"]
    assert answers == ["A1", "A3", "A4", "A5"]


@_LOGS
async def test_a_prompt_sent_with_a_failed_tools_result_is_not_an_answered_run(
    logged: bool,
) -> None:
    turns = [*_SAVED, ("r2", "r1", "u4", "note FAIL"), ("r3", "r2", "u5", "A4", _KILLED)]
    story = await _story(turns, logged=logged)

    await story.turn("r4", "r3", "u6", "A5")

    assert story.told() == "u1 A1 u3 A2 u4 note u5 A4 u6 A5"


@LOGS
@pytest.mark.parametrize("keep", [None, 1, 2])
async def test_an_edit_posted_again_ahead_of_a_new_prompt_keeps_its_own_answer(
    keep: int | None, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    story = await _edited("note FAIL", keep)

    await story.turn("r4", "r3", "u3* u6", "A5")

    # After a compaction an older log leaves the old answer out, and the edit's own with it.
    whole = copied or keep is None
    assert story.told() == ("u1 A1 u3* A3 u5 note u6 A5" if whole else "u1 A1 u3* u5 u6 A5")


@pytest.mark.parametrize("keep", [None, 1, 2, 4])
@pytest.mark.parametrize("script", ["note FAIL", "note note FAIL"])
async def test_a_stored_call_keeps_its_result_when_the_next_prompt_is_edited(
    keep: int | None, script: str
) -> None:
    turns = [
        _SAVED[0],
        ("r1", "r0", "u3 u4", script, _KILLED),
        ("r2", "r1", "u5 u6", "A3", _KILLED),
    ]
    story = await _story(turns, keep=keep)

    await story.turn("r3", "r2", "u6*", "A4")

    row = _row(story.store)
    called = [call["id"] for m in row for call in m.get("toolCalls") or ()]
    assert called
    assert [m["toolCallId"] for m in row if m["role"] == "tool"] == called
