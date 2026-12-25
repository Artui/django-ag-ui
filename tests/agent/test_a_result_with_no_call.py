from __future__ import annotations

import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _BROWSER,
    _PICKED,
    _answer,
    _asks,
    _exchange,
    _Purges,
)
from tests.agent.test_an_approval_posted_with_the_whole_thread import (
    _MOUNTS,
    _POSTED,
    _each_record,
    _thread,
)
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _route, _server, _state
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.agent.test_resumed_history_through_the_view import _user, _user_named
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

_ASKED = _POSTED[0]
_AND = _user("u2", "and")
_RESULT = {"id": "gone-1", "role": "tool", "toolCallId": "c-gone", "content": "7"}
_CALL = _asks("c-gone", "look", {})
_DENIED = _answer("c-purge", approved=False)


def _delivers(*messages: dict[str, Any]) -> dict[str, Any]:
    """The record of the ``messages`` a tool enqueued."""
    kind = ENQUEUED_MESSAGES_ACTIVITY_TYPE
    content = {"messages": list(messages)}
    return {"id": "delivery", "role": "activity", "activityType": kind, "content": content}


async def _refused(thread: _Purges, *posted: Any, calls: Any = ("c-gone",), **options: Any) -> None:
    """Post a thread that has to run nothing, reach no model and save nothing."""
    asked, rows = len(thread.seen), dict(thread.store.rows)
    response = await thread.answered("refused", *posted, **options)
    assert response.status_code == 400
    assert json.loads(response.content) == {
        "error": "no message before those tool results makes their calls",
        "calls": list(calls),
        "thread_id": "t1",
    }
    assert (thread.ran, len(thread.seen), thread.store.rows) == ([], asked, rows)


@pytest.mark.parametrize(
    ("posted", "answers"),
    [
        ([_ASKED, _RESULT], []),
        ([_ASKED, _RESULT, _AND], []),
        ([*_POSTED, _RESULT], [_DENIED]),
        ([*_POSTED, _RESULT], [_APPROVED]),
    ],
    ids=["last", "before-a-prompt", "beside-a-denial", "beside-an-approval"],
)
@_each_record
async def test_a_result_whose_call_is_not_in_the_thread_is_refused(
    mount: str, posted: list[Any], answers: list[Any]
) -> None:
    thread = await _thread(mount)

    await _refused(thread, *posted, answers=answers)


@pytest.mark.parametrize(
    "posted",
    [
        [_RESULT, _CALL],
        [_delivers(_RESULT)],
        [_delivers(_CALL), _RESULT],
        [_CALL, _delivers(_RESULT)],
        [{**_CALL, "subagentRunId": "child"}, _RESULT],
    ],
    ids=[
        "ahead-of-its-call",
        "in-a-delivery",
        "call-in-a-delivery",
        "result-in-a-delivery",
        "a-sub-agents-call",
    ],
)
async def test_a_call_the_result_cannot_be_read_against_does_not_count(posted: list[Any]) -> None:
    thread = await _thread("steps")

    await _refused(thread, _ASKED, *posted, _AND)


async def test_each_call_is_named_once_and_in_order() -> None:
    thread = await _thread("steps")
    results = [{**_RESULT, "id": f"r-{at}", "toolCallId": call} for at, call in enumerate("bab")]

    await _refused(thread, _ASKED, *results, _delivers(_RESULT), calls=["b", "a", "c-gone"])


@pytest.mark.parametrize(
    "posted",
    [
        [_CALL, _RESULT],
        [_delivers(_CALL, _RESULT)],
        [_delivers(_delivers(_RESULT))],
        [{**_delivers(), "content": {"messages": "none"}}],
        [{**_delivers(_RESULT), "activityType": "a-hosts-own"}],
        [{**_RESULT, "subagentRunId": "child"}],
    ],
    ids=[
        "with-its-call",
        "a-delivery-of-both",
        "a-delivery-in-a-delivery",
        "a-malformed-delivery",
        "another-activity",
        "a-sub-agents-result",
    ],
)
async def test_a_thread_the_model_can_read_still_runs(posted: list[Any]) -> None:
    thread = await _thread("steps")

    frames = await thread.post("second", _ASKED, *posted, _AND)

    assert frames[-1]["type"] == "RUN_FINISHED"


@pytest.mark.parametrize("mount", ["runs", "both"])
async def test_the_next_post_on_the_thread_runs(mount: str) -> None:
    thread = await _thread(mount)
    await _refused(thread, *_POSTED, _RESULT, answers=[_DENIED])
    owner = SimpleNamespace(user=thread.options["get_user"](None))
    state = await DefaultRunStore().get("t1", request=owner)
    assert state is not None
    assert (state.status, state.active_run_id) == (ThreadRunStatus.WAITING, None)

    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_resume_can_send_a_result_without_the_call_it_holds(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), _BROWSER, **_MOUNTS[mount])
    await thread.post("first", _ASKED)

    await thread.post("second", _PICKED, source="first")

    assert _exchange(thread.seen[-1]) == [("call", "c-pick", {}), ("result", "c-pick", "7")]


@pytest.mark.parametrize("posted", [[_RESULT, _CALL], [_delivers(_RESULT)]], ids=["ahead", "in"])
async def test_a_resume_of_a_history_that_cannot_be_read_is_refused(posted: list[Any]) -> None:
    thread = await _thread("steps")

    await _refused(thread, *posted, _AND, source="first")


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_resume_that_answers_a_call_beside_such_a_delivery_is_refused(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), _BROWSER, **_MOUNTS[mount])
    await thread.post("first", _ASKED)

    await _refused(thread, _ASKED, _PICKED, _delivers(_RESULT), source="first")


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_resume_can_send_a_result_of_a_call_nothing_holds(mount: str) -> None:
    """The adapter drops it, so the model is never shown it and the run goes on."""
    thread = _Purges(await _user_named("approver"), _BROWSER, **_MOUNTS[mount])
    await thread.post("first", _ASKED)

    frames = await thread.post("second", _ASKED, _RESULT, _AND, source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert "c-gone" not in str(thread.seen[-1])


async def test_a_resume_of_a_parked_run_leaving_its_call_open_is_answered_as_before() -> None:
    thread = await _thread("both")

    response = await thread.answered("second", _RESULT, source="first")

    assert response.status_code == 400
    assert json.loads(response.content)["unanswered"] == ["c-purge"]


async def test_a_resume_of_a_parked_run_on_a_step_store_alone_goes_on_as_before() -> None:
    thread = await _thread("steps")

    frames = await thread.post("second", _RESULT, source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"


async def test_a_queued_start_with_such_a_result_claims_and_enqueues_nothing() -> None:
    class _Late:
        def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = _server(_Model(), _Late())
    queue = WorkerQueue(AGUIHeadlessRunner(server))

    body = _queued_body("r1", messages=[_ASKED, _RESULT])
    response = await _route(server, "endpoint")(_queued_post(body))

    assert (response.status_code, json.loads(response.content)["calls"]) == (400, ["c-gone"])
    assert (queue.enqueued, await _state()) == ([], None)
