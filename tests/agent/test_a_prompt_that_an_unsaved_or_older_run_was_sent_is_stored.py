from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.capabilities import CompactionThreshold

from tests.agent.test_a_branch_shows_the_files_its_model_read import _ONE, _image, _prompt, _text
from tests.agent.test_a_note_of_a_killed_retry import _Retried
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _thread,
    _user,
)
from tests.agent.test_a_resume_shows_only_what_its_run_read import _AddsAPrompt
from tests.agent.test_resumed_history_through_the_view import _user_named
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)

_STORES = pytest.mark.parametrize("stores", [{}, {"run_store": None}], ids=["run-store", "steps"])
_A, _B = _image("a"), _image("b")


def _prompts(thread: Any) -> list[tuple[str, Any]]:
    return [(entry["id"], entry["content"]) for entry in thread.row if entry["role"] == "user"]


def _content(*prompts: dict[str, Any]) -> list[tuple[str, Any]]:
    return [(prompt["id"], prompt["content"]) for prompt in prompts]


@_STORES
@pytest.mark.parametrize(
    ("first", "edited", "adds", "fails"),
    [
        pytest.param([_ONE, _A], [_text("two"), _B], False, False, id="text-edited-too"),
        pytest.param([_A], [_text("two"), _B], False, False, id="only-an-image"),
        pytest.param([_ONE, _A], [_ONE, _B], True, False, id="host-added-a-prompt"),
        pytest.param([_ONE, _A], [_ONE, _B], False, True, id="after-a-failed-run"),
    ],
)
async def test_a_branch_shows_the_text_and_the_image_its_run_was_sent(
    first: Any, edited: Any, adds: bool, fails: bool, stores: dict[str, Any]
) -> None:
    capabilities = [_AddsAPrompt()] if adds else []
    thread = await _thread("branch", _sliding(), capabilities=capabilities, **stores)
    await thread.turn("m0", **({"fails": True} if fails else {"notes": []}))
    await thread.turn("r1", source="m0", posted=[_prompt("m1", first)], notes=[])
    await thread.turn("r2", source="r1", posted=[_prompt("m1", edited)], notes=[])

    await thread.turn("m3", source="r1", notes=[])

    sent = _content(_user("m0", "m0"), _prompt("m1", first), _user("m3", "m3"))
    assert _prompts(thread) == sent


@_STORES
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("ahead", [[[_A]], ["text", [_A]], [[_A], [_B]]], ids=["1", "2", "3"])
async def test_an_image_posted_ahead_of_a_prompt_asked_again_is_stored(
    ahead: list[Any], killed: bool, stores: dict[str, Any]
) -> None:
    thread = await _thread("images", _sliding(), capabilities=[], **stores)
    await thread.turn("m0", notes=[])
    posted = [_prompt(f"p{at}", content) for at, content in enumerate([*ahead, "last"])]
    await thread.turn("r1", source="m0", posted=posted, notes=[], killed=killed)
    await thread.turn("r2", source="r1", posted=posted[-1:], notes=[])

    await thread.turn("m3", source="r1", notes=[])

    assert _prompts(thread) == _content(_user("m0", "m0"), *posted, _user("m3", "m3"))


@_STORES
@pytest.mark.parametrize("text", ["m2", "edited"])
async def test_a_prompt_posted_ahead_of_a_stored_one_is_stored_after_two_killed_runs(
    text: str, stores: dict[str, Any]
) -> None:
    thread = await _thread("order", _sliding(), capabilities=[], **stores)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    posted = [_user("n", "n"), _user("m2", "m2")]
    await thread.turn("k1", source="m2", posted=posted, notes=[], killed=True, fails=True)
    await thread.turn("k2", source="k1", posted=[_user("m2", text)], notes=[], killed=True)

    await thread.turn("m3", source="k2", notes=[])

    ids = [("m1", "m1"), ("n", "n"), ("m2", text), ("m3", "m3")]
    assert _prompts(thread) == ids


@_STORES
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])
@pytest.mark.parametrize("posted", [["m3"], ["edited"], ["m3", "q"]], ids=["same", "edited", "new"])
async def test_a_killed_run_on_an_older_run_keeps_its_prompt_after_a_later_one_is_sent(
    posted: list[str], fails: bool, stores: dict[str, Any]
) -> None:
    thread = await _thread("older", _sliding(), capabilities=[], **stores)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    await thread.turn("n", source="m1", notes=[], killed=True, fails=fails)
    sent = [_user("q" if text == "q" else "m3", text) for text in posted]
    await thread.turn("k2", source="n", posted=sent, notes=[], killed=True)

    await thread.turn("m4", source="k2", notes=[])

    assert _prompts(thread) == [("m1", "m1"), ("n", "n"), *_content(*sent), ("m4", "m4")]


@_STORES
async def test_a_killed_retry_that_answered_in_the_same_words_drops_the_old_call(
    stores: dict[str, Any],
) -> None:
    thread = _Retried(await _user_named("same"), None, alike=True, **stores)
    await thread.turn("m1", notes=[["a note"]])
    assert "tool" in [entry["role"] for entry in thread.row]
    await thread.retry("again", killed=True, notes=[])

    await thread.turn("m2", source="again", notes=[])

    assert [entry["role"] for entry in thread.row] == ["user", "assistant"] * 2


@_STORES
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "failed"])
@pytest.mark.parametrize("text", ["b", "edited"])
async def test_a_prompt_of_a_killed_first_run_is_stored_when_the_one_after_it_is_asked_again(
    text: str, fails: bool, stores: dict[str, Any]
) -> None:
    thread = await _thread("first", _sliding(), capabilities=[], **stores)
    posted = [_user("a", "a"), _user("b", "b")]
    await thread.turn("k", posted=posted, notes=[["a note"]], killed=True, fails=fails)

    await thread.turn("r", source="k", posted=[_user("b", text)], notes=[])

    assert _prompts(thread) == [("a", "a"), ("b", text)]


@LOGS
@_STORES
async def test_an_edit_after_a_compaction_keeps_the_prompt_of_a_killed_run_before_it(
    stores: dict[str, Any], copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    capabilities = [_copying(1), CompactionThreshold(tokens=15)]
    thread = await _thread("compacted", _sliding(), capabilities=capabilities, **stores)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    await thread.turn("n", source="m1", notes=[], killed=True)
    edited = [_user("m3", "edited")]
    await thread.turn("k", source="n", posted=edited, notes=[], killed=True)

    await thread.turn("m4", source="k", notes=[])

    # Only another branch holds m2: a mount with no log of the thread cannot tell.
    branch = [] if copied and "run_store" not in stores else [("m2", "m2")]
    prompts = [("m1", "m1"), *branch, ("n", "n"), ("m3", "edited"), ("m4", "m4")]
    assert _prompts(thread) == prompts


@_STORES
@pytest.mark.parametrize("edits", [False, True], ids=["resumed", "after-a-killed-edit"])
async def test_a_killed_prompt_sent_again_ahead_of_another_keeps_its_answer_after_it(
    edits: bool, stores: dict[str, Any]
) -> None:
    thread = await _thread("again", _sliding(), capabilities=[], **stores)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[], killed=True)
    posted = [_user("m2", "m2"), _user("n", "n")]
    await thread.turn("k", source="m2", posted=posted, notes=[], killed=True)
    if edits:
        edited = [_user("m1", "edited")]
        await thread.turn("e", source="k", posted=edited, notes=[], killed=True)

    await thread.turn("m3", source="k", notes=[])

    said = [entry["content"] for entry in thread.row]
    last = "Answer 5." if edits else "Answer 4."
    answers = ["m1", "Answer 1.", "m2", "Answer 2.", "n", "Answer 3.", "m3", last]
    assert said == answers
