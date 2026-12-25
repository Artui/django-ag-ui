from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models.stored_snapshot import StoredSnapshot
from django_spec_agents.contrib.store.models.stored_step_event import StoredStepEvent
from pydantic_ai import FunctionToolset
from pydantic_ai.exceptions import CallDeferred

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_a_resume_that_answers_an_open_call import _answer
from tests.agent.test_agui_view import _drain, _registry
from tests.agent.test_an_approval_of_a_call_that_asks_again import (
    _ASKED,
    _EDITED,
    _YES,
    _asked_again,
    _Confirms,
    _two_calls,
)
from tests.agent.test_an_approval_posted_with_the_whole_thread import _MOUNTS
from tests.agent.test_resumed_history_through_the_view import _frames, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_each_step_store = pytest.mark.parametrize("mount", ["steps", "both"])


async def _asked_again_by_a_resume(mount: str, **options: Any) -> _Confirms:
    """A thread whose call was approved once, by a resume, and is held again."""
    thread = _Confirms(await _user_named("approver"), **{**_MOUNTS[mount], **options})
    await thread.post("first", _ASKED)
    frames = await thread.post("second", answers=[_YES], source="first")
    asked = [i["toolCallId"] for i in frames[-1]["outcome"]["interrupts"]]
    assert (asked, thread.ran) == (["c-1"], ["old"])
    return thread


async def _resumed(thread: _Confirms, run_id: str, *messages: Any, **options: Any) -> Any:
    """The events of a resume the server takes."""
    response = await thread.answered(run_id, *messages, **options)
    assert response.status_code == 200
    return _frames(await _drain(response))


async def _not_resumed(thread: _Confirms, source: str, *answers: Any, **options: Any) -> None:
    """Resume ``source`` with an approval that has to run nothing, reach no model, save nothing."""
    ran, asked, rows = list(thread.ran), len(thread.seen), dict(thread.store.rows)
    response = await thread.answered("refused", answers=answers or [_YES], source=source, **options)
    body = {"error": "no resumable run", "run_id": source}
    assert (response.status_code, json.loads(response.content)) == (404, body)
    assert (thread.ran, len(thread.seen), thread.store.rows) == (ran, asked, rows)


@_each_step_store
async def test_a_resume_approves_a_call_that_asks_again(mount: str) -> None:
    thread = await _asked_again_by_a_resume(mount)

    frames = await _resumed(thread, "third", answers=[_YES], source="second")

    assert (frames[-1]["outcome"]["type"], thread.ran) == ("success", ["old", "old"])
    assert _said(thread.row) == ["purge it", "call", "result", "done"]
    frames = await thread.post("fourth", answers=[_YES], source="third")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old", "old"])


@_each_step_store
async def test_each_resume_approves_a_call_that_asks_a_third_time(mount: str) -> None:
    thread = await _asked_again_by_a_resume(mount, asks=3)

    await _resumed(thread, "third", answers=[_YES], source="second")
    frames = await _resumed(thread, "fourth", answers=[_YES], source="third")

    assert (frames[-1]["outcome"]["type"], thread.ran) == ("success", ["old", "old", "old"])


@_each_step_store
async def test_a_resume_of_the_run_that_asked_again_runs_the_edited_arguments(mount: str) -> None:
    thread = await _asked_again(mount, _EDITED)

    await _resumed(thread, "third", answers=[_YES], source="second")

    assert thread.ran == ["older", "older"]


async def test_a_resume_that_edits_a_call_held_again_needs_a_run_store() -> None:
    thread = await _asked_again_by_a_resume("steps")
    await _not_resumed(thread, "second", _EDITED)


async def test_a_resume_that_denies_a_call_held_again_tells_the_model() -> None:
    thread = await _asked_again_by_a_resume("steps")

    denial = _answer("c-1", approved=False, reason="keep them")
    await _resumed(thread, "third", answers=[denial], source="second")

    results = [p.content for m in thread.seen[-1] for p in m.parts if p.part_kind == "tool-return"]
    assert (results, thread.ran) == (["keep them"], ["old"])


@_each_step_store
async def test_a_resume_does_not_run_again_a_call_that_failed_once_approved_again(
    mount: str,
) -> None:
    thread = await _asked_again_by_a_resume(mount)
    thread.fails = "confirm"
    frames = await _resumed(thread, "third", answers=[_YES], source="second")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old", "old"])
    thread.fails = None

    await _not_resumed(thread, "third")


@pytest.mark.parametrize("saved", [True, False], ids=["history-saved", "nothing-saved"])
async def test_a_resume_does_not_run_again_a_call_cut_off_after_its_approval(saved: bool) -> None:
    thread = await _asked_again_by_a_resume("steps")
    thread.fails = "confirm"
    await _resumed(thread, "third", answers=[_YES], source="second")
    thread.fails = None
    # What a worker that stops part way leaves: no record of how the run ended.
    await StoredStepEvent.objects.filter(run_id="third", kind="run_failed").adelete()
    if not saved:
        await StoredSnapshot.objects.filter(run_id="third").adelete()

    await _not_resumed(thread, "third")


@_each_step_store
async def test_a_resume_on_another_thread_does_not_run_a_call_held_again(mount: str) -> None:
    thread = await _asked_again_by_a_resume(mount)
    await _not_resumed(thread, "second", thread_id="t2")


@_each_step_store
async def test_a_resume_by_another_user_does_not_run_a_call_held_again(mount: str) -> None:
    thread = await _asked_again_by_a_resume(mount)
    other = await _user_named("someone-else")
    options = {**thread.options, "get_user": lambda _request: other}
    thread.view = DjangoAGUIView(_registry(), **options)

    await _not_resumed(thread, "second")


async def test_a_resume_approves_only_the_call_that_asked_again() -> None:
    yes = _answer("c-2", approved=True)
    thread, _ = await _two_calls("steps", _YES, yes, asks=2)

    await _not_resumed(thread, "second", _YES, yes)
    await _resumed(thread, "third", answers=[_YES], source="second")

    assert (thread.ran, thread.wiped) == (["old", "old"], ["logs"])


async def test_a_resume_answers_a_call_that_waits_for_a_result_once_approved() -> None:
    thread = _Confirms(await _user_named("approver"), **_MOUNTS["steps"])
    thread.again = CallDeferred(kind="question")
    await thread.post("first", _ASKED)
    await thread.post("second", answers=[_YES], source="first")
    await _not_resumed(thread, "second")

    result = {"id": "r1", "role": "tool", "toolCallId": "c-1", "content": "blue"}
    await _resumed(thread, "third", result, source="second")

    results = [p.content for m in thread.seen[-1] for p in m.parts if p.part_kind == "tool-return"]
    assert (results, thread.ran) == (["blue"], ["old"])


@pytest.mark.parametrize("answer", [_YES, _EDITED], ids=["as-held", "edited"])
@_each_step_store
async def test_an_approval_that_carries_a_run_to_another_thread_runs_nothing(
    mount: str, answer: dict[str, Any]
) -> None:
    thread = _Confirms(await _user_named("approver"), **_MOUNTS[mount])
    thread.script.insert(0, [("look", {}, "c-look")])
    toolset = FunctionToolset([thread.confirm, thread._look])
    options = {**thread.options, "toolsets": [toolset]}
    thread.view = DjangoAGUIView(_registry(), **options)
    await thread.post("first", _ASKED)

    frames = await thread.post("second", answers=[answer], source="first", thread_id="t2")

    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", [])


async def test_a_resume_approves_a_call_held_again_for_an_anonymous_caller() -> None:
    keeper = SimpleNamespace(user=await _user_named("keeper"))
    options: dict[str, Any] = {
        "get_user": lambda _request: AnonymousUser(),
        "require_authenticated": False,
        # The default step store serves no anonymous caller, so this one reads as ``keeper``.
        "step_store": lambda _request: DefaultStepStore(keeper),
    }
    thread = await _asked_again_by_a_resume("both", **options)

    await _resumed(thread, "third", answers=[_YES], source="second")

    assert thread.ran == ["old", "old"]


async def test_with_a_run_store_a_resume_approves_a_call_held_again_once() -> None:
    thread = await _asked_again_by_a_resume("both")
    await _resumed(thread, "third", answers=[_YES], source="second")

    await _not_resumed(thread, "second")


async def test_a_held_call_outlives_the_events_of_the_run_that_made_it() -> None:
    thread = _Confirms(await _user_named("approver"), asks=1, **_MOUNTS["steps"])
    await thread.post("first", _ASKED)
    await StoredStepEvent.objects.filter(run_id="first").adelete()

    await _resumed(thread, "second", answers=[_YES], source="first")

    assert thread.ran == ["old"]
