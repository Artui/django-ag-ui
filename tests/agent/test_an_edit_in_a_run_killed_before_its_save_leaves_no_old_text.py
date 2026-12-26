from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import UserPromptPart

from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.unsaved_runs import _placed
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _asked,
    _sliding,
    _Thread,
    _thread,
)
from tests.agent.test_resumed_history_through_the_view import _prompts, _user

pytestmark = pytest.mark.django_db(transaction=True)

_F, _X = _user("f", "f edited"), _user("x", "x")
_POSTS = pytest.mark.parametrize(
    "posted", [[_F], [_F, _X], [_X, _F]], ids=["alone", "before-a-new-one", "after-a-new-one"]
)
_BEFORE = [("m1", "m1"), "Answer 1.", ("m2", "m2"), "Answer 2."]


class _Adds(AbstractCapability[Any]):
    """A host's own words, sent as a user part after the prompt of each new request."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        last = request_context.messages[-1]
        if isinstance(last.parts[-1], UserPromptPart) and last.parts[-1].content != "Be brief.":
            last.parts = [*last.parts, UserPromptPart("Be brief.")]
        return request_context


class _Rewords(AbstractCapability[Any]):
    """A host that puts its own words into each new prompt."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        last = request_context.messages[-1]
        last.parts = [replace(part, content=f"In short: {part.content}") for part in last.parts]
        return request_context


def _stored(thread: _Thread) -> list[Any]:
    """The whole stored thread: a prompt as its id and text, a step as its text or its call."""
    _asked(thread)
    out: list[Any] = []
    for message in thread.row:
        if message["role"] == "user":
            out.append((message["id"], message["content"]))
        elif message["role"] == "tool":
            out.append(f"result {message['toolCallId']}")
        else:
            out += [f"call {call['id']}" for call in message.get("toolCalls") or ()]
            out += [message["content"]] if message.get("content") else []
    return out


def _texts(posted: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    return [(message["id"], message["content"]) for message in posted]


async def _after_an_unanswered_prompt(name: str, *, source: str = "f") -> _Thread:
    """A thread whose prompt ``f`` got no answer, then a run ``n`` of ``source``, killed."""
    thread = await _thread(name, _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("f", source="m2", notes=[], fails=True)
    await thread.turn("n", source=source, notes=[], killed=True)
    return thread


@_POSTS
async def test_an_edit_of_an_unanswered_prompt_replaces_the_killed_run_that_was_sent_it(
    posted: list[dict[str, Any]],
) -> None:
    thread = await _after_an_unanswered_prompt("unanswered")
    await thread.turn("e", source="n", posted=posted, notes=[], killed=True)

    await thread.turn("z", source="e", notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts(posted), "Answer 5.", ("z", "z"), "Answer 6."]


@_POSTS
@pytest.mark.parametrize("compacts", [False, True], ids=["whole", "compacted"])
async def test_an_edit_of_an_unanswered_prompt_replaces_the_text_its_own_run_was_sent(
    compacts: bool, posted: list[dict[str, Any]]
) -> None:
    thread = await _thread("own-run", _sliding(3), **({} if compacts else {"capabilities": []}))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("f", source="m2", notes=[], fails=True)
    await thread.turn("e", source="f", posted=posted, notes=[], killed=True)

    await thread.turn("z", source="e", notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts(posted), "Answer 4.", ("z", "z"), "Answer 5."]


async def test_an_edit_that_got_no_answer_either_replaces_the_killed_run_too() -> None:
    thread = await _after_an_unanswered_prompt("unanswered-twice")
    await thread.turn("e", source="n", posted=[_F, _X], notes=[], fails=True, killed=True)

    await thread.turn("z", source="e", notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts([_F, _X]), ("z", "z"), "Answer 6."]


@_POSTS
async def test_an_edit_of_an_unanswered_prompt_in_the_run_that_is_saved_replaces_it_too(
    posted: list[dict[str, Any]],
) -> None:
    thread = await _after_an_unanswered_prompt("unanswered-saved")

    await thread.turn("e", source="n", posted=posted, notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts(posted), "Answer 5."]


@_POSTS
@pytest.mark.parametrize("source", ["m1", "m2"])
async def test_a_killed_run_that_was_never_sent_the_edited_prompt_keeps_its_turn(
    source: str, posted: list[dict[str, Any]]
) -> None:
    thread = await _after_an_unanswered_prompt("brancher", source=source)
    await thread.turn("e", source="n", posted=posted, notes=[], killed=True)

    await thread.turn("z", source="e", notes=[])

    before = _BEFORE[: 2 if source == "m1" else 4]
    turns = [("n", "n"), "Answer 4.", *_texts(posted), "Answer 5.", ("z", "z"), "Answer 6."]
    assert _stored(thread) == [*before, *turns]


@pytest.mark.parametrize("more", [[], [_X]], ids=["alone", "before-a-new-one"])
async def test_an_edit_of_a_killed_runs_prompt_that_a_compaction_lost_replaces_the_later_turns(
    more: list[dict[str, Any]],
) -> None:
    thread = await _thread("compacted", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", killed=True)
    assert "m2" not in _prompts(thread.seen[-1])

    posted = [_user("m2", "m2 edited"), *more]
    await thread.turn("m4", source="m3", posted=posted, notes=[])

    assert _stored(thread) == [("m1", "m1"), "Answer 1.", *_texts(posted), "Answer 6."]


@pytest.mark.parametrize(("keep", "calls"), [(1, 1), (1, 2), (3, 2)])
async def test_an_edit_after_a_compaction_keeps_every_turn_saved_before_the_killed_run(
    keep: int, calls: int
) -> None:
    thread = await _thread("saved-turns", _sliding(keep))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    await thread.turn("m4", source="m3", notes=[[]] * calls, killed=True)
    # The compaction kept no prompt between the first one and the killed run's.
    assert not {"m2", "m3"} & set(_prompts(thread.seen[-1]))

    posted = [_user("m4", "m4 edited")]
    await thread.turn("e", source="m4", posted=posted, notes=[])

    turns = [("m3", "m3"), "Answer 3.", ("m4", "m4 edited"), f"Answer {calls + 5}."]
    assert _stored(thread) == [*_BEFORE, *turns]


@pytest.mark.parametrize("host", [_Adds, _Rewords])
@pytest.mark.parametrize("fails", [False, True], ids=["answered", "unanswered"])
async def test_an_edit_keeps_every_saved_turn_where_the_host_changed_what_the_model_read(
    fails: bool, host: type[AbstractCapability[Any]]
) -> None:
    thread = await _thread("host-words", host(), capabilities=[host()])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    posted = [_F, _user("n", "n")]
    await thread.turn("r2", source="m2", posted=posted, notes=[], killed=True, fails=fails)

    posted = [_user("f", "f edited twice"), _X]
    await thread.turn("e", source="r2", posted=posted, notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts(posted), "Answer 4."]


async def test_an_edit_of_a_killed_branch_drops_the_turns_the_branch_left_out() -> None:
    thread = await _thread("killed-branch", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    await thread.turn("f", source="m2", notes=[], killed=True)

    await thread.turn("e", source="f", posted=[_F], notes=[])

    assert _stored(thread) == [*_BEFORE, ("f", "f edited"), "Answer 5."]


async def test_an_edit_of_a_prompt_whose_post_a_killed_run_edited_replaces_that_edit() -> None:
    thread = await _thread("joint-post", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    posted = [_user("m2", "m2"), _user("m3", "m3")]
    await thread.turn("r2", source="m1", posted=posted, notes=[], killed=True)
    edited = [_user("m3", "m3 edited")]
    await thread.turn("r3", source="r2", posted=edited, notes=[], killed=True)

    posted = [_user("m2", "m2 edited"), _X]
    await thread.turn("r4", source="r3", posted=posted, notes=[])

    assert _stored(thread) == [("m1", "m1"), "Answer 1.", *_texts(posted), "Answer 4."]


async def _after_a_failed_call(name: str, *, killed: bool = False, **options: Any) -> _Thread:
    """A thread whose run ``r2`` was sent two prompts, called a tool and then failed."""
    thread = await _thread(name, _sliding(), **options)
    await thread.turn("m1", notes=[])
    posted = [_user("m2", "m2"), _user("m3", "m3")]
    await thread.turn("r2", source="m1", posted=posted, fails=True, killed=killed)
    return thread


async def test_an_edit_sent_after_the_result_of_a_failed_run_replaces_what_that_run_was_sent() -> (
    None
):
    thread = await _after_a_failed_call("failed-call", killed=True, capabilities=[])
    edited = [_user("m2", "m2 edited")]
    await thread.turn("r3", source="r2", posted=edited, notes=[], killed=True)

    await thread.turn("z", source="r3", notes=[])

    turns = [("m2", "m2 edited"), "Answer 4.", ("z", "z"), "Answer 5."]
    assert _stored(thread) == [("m1", "m1"), "Answer 1.", *turns]


async def test_an_edit_of_the_first_prompt_sent_with_a_stored_result_replaces_its_turn() -> None:
    thread = await _after_a_failed_call("stored-result", capabilities=[])
    before = _stored(thread)
    posted = [_user("m4", "m4"), _user("m5", "m5")]
    await thread.turn("r3", source="r2", posted=posted, notes=[], killed=True)

    await thread.turn("r4", source="r3", posted=[_user("m4", "m4 edited")], notes=[])

    assert before[-2:] == ["call c1", "result c1"]
    assert _stored(thread) == [*before, ("m4", "m4 edited"), "Answer 5."]


@pytest.mark.parametrize("compacts", [False, True], ids=["whole", "compacted"])
async def test_a_result_sent_again_to_a_killed_run_is_stored_once(compacts: bool) -> None:
    options: dict[str, Any] = {} if compacts else {"capabilities": []}
    thread = await _after_a_failed_call("result-once", **options)
    before = _stored(thread)
    await thread.turn("m4", source="r2", notes=[], killed=True)

    await thread.turn("z", source="m4", notes=[])

    assert _stored(thread) == [*before, ("m4", "m4"), "Answer 4.", ("z", "z"), "Answer 5."]


async def test_an_edit_goes_by_the_killed_run_where_a_new_prompt_reads_as_the_old_text() -> None:
    thread = await _after_an_unanswered_prompt("reads-as-the-old")
    posted = [_F, _user("x", "f")]
    await thread.turn("e", source="n", posted=posted, notes=[], killed=True)

    await thread.turn("z", source="e", notes=[])

    assert _stored(thread) == [*_BEFORE, *_texts(posted), "Answer 5.", ("z", "z"), "Answer 6."]


async def test_an_edit_ahead_of_an_answer_in_a_post_of_the_whole_thread_cuts_nothing() -> None:
    thread = await _thread("whole-post", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", killed=True)
    assert "m2" not in _prompts(thread.seen[-1])
    whole = [*thread.row, _X]
    whole[2] = _user("m2", "m2 edited")

    await thread.turn("e", source="m3", posted=whole, notes=[])

    stored = _stored(thread)
    assert stored[:5] == [*_BEFORE, ("m3", "m3")]
    assert stored[-2:] == [("x", "x"), "Answer 5."]


@pytest.mark.parametrize("compacts", [False, True], ids=["whole", "compacted"])
async def test_an_edit_beside_a_new_prompt_drops_the_unanswered_one_sent_after_it(
    compacts: bool,
) -> None:
    thread = await _thread("beside-new", _sliding(), **({} if compacts else {"capabilities": []}))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    edited = [_user("m2", "m2 edited")]
    await thread.turn("r2", source="m2", posted=edited, notes=[], killed=True)
    await thread.turn("m4", source="r2", notes=[], fails=True, killed=True)

    posted = [_user("m2", "m2 edited twice"), _X]
    await thread.turn("e", source="m4", posted=posted, notes=[[]] if compacts else [])

    assert _stored(thread)[:4] == [("m1", "m1"), "Answer 1.", *_texts(posted)]


def test_a_killed_run_put_after_a_note_still_answers_its_call() -> None:
    assert _placed(UnsavedRun("r1", (_F,), answers=True)) == NotedRun(
        "r1", (_F,), steps=(), answers=True
    )


@pytest.mark.parametrize("retries", [1, 2])
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
async def test_an_edit_keeps_a_prompt_posted_beside_one_that_a_killed_branch_asked_again(
    killed: bool, retries: int
) -> None:
    """The branch was never sent the edited prompt, so the edit replaces nothing of it."""
    thread = await _thread("branch-of-two", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    both = [_user("a", "a"), _user("b", "b")]
    await thread.turn("r0", source="m2", posted=both, notes=[], killed=killed)
    for at in range(retries):
        await thread.turn(f"r{at + 1}", source=f"r{at}", posted=both[1:], notes=[], killed=killed)

    edit = [_user("m3", "m3 edited")]
    await thread.turn("e", source=f"r{retries}", posted=edit, notes=[])

    answers = [f"Answer {4 + retries}.", ("m3", "m3 edited"), f"Answer {5 + retries}."]
    assert _stored(thread) == [*_BEFORE, ("a", "a"), ("b", "b"), *answers]


@pytest.mark.parametrize("compacts", [False, True], ids=["whole", "compacted"])
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
async def test_an_edit_drops_a_prompt_that_a_killed_branch_had_already_replaced(
    killed: bool, compacts: bool
) -> None:
    options = {} if compacts else {"capabilities": []}
    thread = await _thread("replaced-returns", _sliding(), **options)
    both = [_user("a", "a"), _user("b", "b")]
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("r1", source="m2", posted=both, notes=[], killed=killed)
    await thread.turn("r2", source="r1", posted=both[1:], notes=[], killed=killed)
    edit = [_user("m2", "m2 edited")]
    await thread.turn("e", source="r2", posted=edit, notes=[], killed=killed)

    await thread.turn("z", source="e", notes=[])

    said = [message["content"] for message in thread.row if message["role"] == "user"]
    assert said == ["m1", "m2 edited", "z"]
