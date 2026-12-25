from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from tests.agent.test_a_resume_approves_only_a_held_call import (
    _ASK,
    _PURGE,
    _each_start,
    _Parks,
    _result,
)
from tests.agent.test_a_resume_that_answers_an_open_call import _answer, _exchange
from tests.agent.test_queued_browser_start import _drain, _post, _route
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)

_APPROVED = _answer("c-purge", approved=True)


async def _parked_later(call: Any) -> _Parks:
    """A thread whose run ``first`` ended with an answer, and whose run ``second`` made ``call``."""
    thread = _Parks()
    await thread.post("first", _user("u1", "hello"))
    thread.calls = [call]
    await thread.post("second", _user("u1", "hello"), _user("u2", "go"))
    status, last, *_ = await thread.parked()
    assert (status, last, thread.ran) == (ThreadRunStatus.WAITING, "second", [])
    return thread


async def _finds_nothing(thread: _Parks, *messages: Any, queued: bool, answers: Any = ()) -> None:
    """Answer in a resume of ``first``, which has to run and queue nothing and keep the park."""
    before = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))

    response = await thread.post(
        "misnamed", *messages, source="first", answers=answers, queued=queued
    )

    after = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))
    assert after == before
    assert response is not None and response.status_code == 404
    assert json.loads(response.content) == {"error": "no resumable run", "run_id": "first"}


@pytest.mark.parametrize(
    "answer",
    [
        _APPROVED,
        _answer("c-purge", approved=False),
        {"interruptId": "int-c-purge", "status": "cancelled"},
        _answer("c-other", approved=True),
    ],
    ids=["approved", "denied", "cancelled", "a-call-nothing-waits-on"],
)
@_each_start
async def test_an_answer_that_names_an_earlier_run_leaves_the_waiting_call_open(
    answer: dict[str, Any], queued: bool
) -> None:
    thread = await _parked_later(_PURGE)

    await _finds_nothing(thread, answers=[answer], queued=queued)

    refused = await thread.post("third", source="second", answers=[_APPROVED], queued=queued)
    assert (refused, thread.ran) == (None, ["old"])
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


@_each_start
async def test_a_result_that_names_an_earlier_run_leaves_the_question_open(queued: bool) -> None:
    thread = await _parked_later(_ASK)
    result = _result("c-ask", "blue")

    await _finds_nothing(thread, result, queued=queued)

    assert await thread.post("third", result, source="second", queued=queued) is None
    assert _exchange(thread.seen[-1]) == [("call", "c-ask", {}), ("result", "c-ask", "blue")]


@pytest.mark.parametrize(
    "messages",
    [[_user("u3", "go on")], [_result("c-old", "7"), _user("u3", "go on")]],
    ids=["a-prompt", "a-result-nothing-waits-on"],
)
@_each_start
async def test_a_resume_of_an_earlier_run_that_answers_no_waiting_call_goes_on_from_it(
    messages: list[Any], queued: bool
) -> None:
    thread = await _parked_later(_PURGE)

    refused = await thread.post("third", *messages, source="first", queued=queued)

    assert (refused, thread.ran, len(thread.seen)) == (None, [], 3)
    assert _exchange(thread.seen[-1]) == []
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


async def test_an_answer_that_names_an_earlier_run_of_a_thread_not_parked_ends_in_an_error() -> (
    None
):
    thread = _Parks()
    await thread.post("first", _user("u1", "hello"))
    await thread.post("second", _user("u1", "hello"), _user("u2", "go"))

    assert await thread.post("third", source="first", answers=[_APPROVED]) is None

    status, last, *_ = await thread.parked()
    assert (status, last, thread.ran) == (ThreadRunStatus.FAILED, "third", [])


async def test_a_resume_that_answers_nothing_reads_the_thread_only_to_see_whether_it_is_parked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = await _parked_later(_PURGE)
    reads: list[str] = []
    get = DefaultRunStore.get

    async def counted(store: DefaultRunStore, thread_id: str, **kwargs: Any) -> Any:
        reads.append(thread_id)
        return await get(store, thread_id, **kwargs)

    monkeypatch.setattr(DefaultRunStore, "get", counted)
    body = {
        "threadId": "t1",
        "runId": "third",
        "messages": [_user("u3", "go on")],
        "tools": [],
        "context": [],
        "state": None,
        "forwardedProps": {},
    }

    request = _post(json.dumps(body).encode())
    response = await _route(thread.server, "resume")(request, resume_from="first")

    assert (response.status_code, reads) == (200, ["t1"])
    await _drain(response)
