from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from tests.agent.test_a_resume_approves_only_a_held_call import (
    _CONFIRM,
    _PURGE,
    _each_start,
    _Parks,
)
from tests.agent.test_a_resume_that_answers_an_open_call import _answer, _asks, _exchange
from tests.agent.test_an_approval_posted_with_the_whole_thread import (
    _POSTED,
    _each_mount,
    _thread,
)
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)

_APPROVED = _answer("c-purge", approved=True)
_EDITED = _answer("c-purge", approved=True, editedArgs={"target": "new"})
_DENIED = _answer("c-purge", approved=False, reason="keep them")
_CANCELLED = {"interruptId": "int-c-purge", "status": "cancelled"}
_NO_PAYLOAD = {"interruptId": "int-c-purge", "status": "resolved"}
_BAD: dict[str, list[dict[str, Any]]] = {
    "no-payload": [_NO_PAYLOAD],
    "empty": [{**_NO_PAYLOAD, "payload": {}}],
    "text": [{**_NO_PAYLOAD, "payload": "sent-text"}],
    "approved-as-a-word": [_answer("c-purge", approved="maybe")],
    "edited-arguments-as-text": [_answer("c-purge", approved=True, editedArgs="sent-text")],
    "denied-with-a-number": [_answer("c-purge", approved=False, reason=5)],
    "approved-and-denied": [_APPROVED, _DENIED],
    "denied-for-two-reasons": [_DENIED, _answer("c-purge", approved=False, reason="other")],
    "approved-with-two-arguments": [_APPROVED, _EDITED],
    "a-valid-answer-then-an-invalid-one": [_APPROVED, _NO_PAYLOAD],
}
_each_bad = pytest.mark.parametrize("bad", list(_BAD.values()), ids=list(_BAD))
_each_way = pytest.mark.parametrize("resumes", [True, False], ids=["resume", "whole-thread"])


def _refusal(*ids: str) -> dict[str, Any]:
    return {
        "error": "an answer in resume is not valid, or an interruptId has two different answers",
        "interrupt_ids": list(ids),
        "thread_id": "t1",
    }


def _way(resumes: bool, *calls: Any) -> tuple[list[Any], dict[str, Any]]:
    """What a request that answers ``calls`` posts, and what it resumes."""
    if resumes:
        return [], {"source": "first"}
    asked = [_asks(call_id, name, args) for name, args, call_id in calls]
    together = [made for message in asked for made in message["toolCalls"]]
    return [_user("u1", "go"), {**asked[0], "toolCalls": together}], {}


async def _is_refused(thread: _Parks, *messages: Any, ids: list[str], **options: Any) -> None:
    """Post answers that have to run and queue nothing, and leave the park as it was."""
    before = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))

    response = await thread.post("refused", *messages, **options)

    assert response is not None and response.status_code == 400
    assert json.loads(response.content) == _refusal(*ids)
    after = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))
    assert after == before
    assert after[0][0] is ThreadRunStatus.WAITING


@_each_bad
@_each_way
@_each_start
async def test_an_invalid_answer_is_refused_and_the_correct_one_then_runs_the_call(
    bad: list[dict[str, Any]], resumes: bool, queued: bool
) -> None:
    thread = _Parks(_PURGE)
    await thread.post("first", _user("u1", "go"))
    posted, source = _way(resumes, _PURGE)

    await _is_refused(thread, *posted, ids=["int-c-purge"], answers=bad, queued=queued, **source)

    refused = await thread.post("second", *posted, answers=[_APPROVED], queued=queued, **source)
    assert (refused, thread.ran) == (None, ["old"])
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", "purged old")
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_bad
@_each_mount
async def test_every_mount_refuses_an_invalid_answer_posted_with_the_whole_thread(
    mount: str, bad: list[dict[str, Any]]
) -> None:
    thread = await _thread(mount)
    asked = len(thread.seen)

    response = await thread.answered("refused", *_POSTED, answers=bad)

    assert response.status_code == 400
    assert json.loads(response.content) == _refusal("int-c-purge")
    assert (thread.ran, len(thread.seen)) == ([], asked)
    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])


@_each_bad
async def test_a_mount_with_only_a_step_store_refuses_an_invalid_answer_in_a_resume(
    bad: list[dict[str, Any]],
) -> None:
    thread = await _thread("steps")
    asked = len(thread.seen)

    response = await thread.answered("refused", answers=bad, source="first")

    assert response.status_code == 400
    assert json.loads(response.content) == _refusal("int-c-purge")
    assert (thread.ran, len(thread.seen)) == ([], asked)
    frames = await thread.post("second", answers=[_APPROVED], source="first")
    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])


@pytest.mark.parametrize(
    ("answer", "ran", "told"),
    [
        (_APPROVED, ["old"], "purged old"),
        (_EDITED, ["new"], "purged new"),
        (_DENIED, [], "keep them"),
        (_CANCELLED, [], "Cancelled by user."),
    ],
    ids=["approved", "edited", "denied", "cancelled"],
)
@_each_way
@_each_start
async def test_the_same_answer_sent_twice_is_taken_once(
    answer: dict[str, Any], ran: list[str], told: str, resumes: bool, queued: bool
) -> None:
    thread = _Parks(_PURGE)
    await thread.post("first", _user("u1", "go"))
    posted, source = _way(resumes, _PURGE)

    refused = await thread.post("second", *posted, answers=[answer] * 2, queued=queued, **source)

    assert (refused, thread.ran) == (None, ran)
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", told)
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_mount
async def test_every_mount_takes_the_same_approval_sent_twice(mount: str) -> None:
    thread = await _thread(mount)

    frames = await thread.post("second", *_POSTED, answers=[_APPROVED, _APPROVED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])


@_each_way
@_each_start
async def test_one_invalid_answer_refuses_the_correct_one_beside_it(
    resumes: bool, queued: bool
) -> None:
    thread = _Parks(_PURGE, _CONFIRM)
    await thread.post("first", _user("u1", "go"))
    posted, source = _way(resumes, _PURGE, _CONFIRM)
    ids, answers = ["int-c-confirm"], [_APPROVED, _answer("c-confirm")]

    await _is_refused(thread, *posted, ids=ids, answers=answers, queued=queued, **source)

    answers = [_APPROVED, _answer("c-confirm", approved=False, reason="skip")]
    refused = await thread.post("second", *posted, answers=answers, queued=queued, **source)
    assert (refused, thread.ran) == (None, ["old"])
    assert ("result", "c-confirm", "skip") in _exchange(thread.seen[-1])


async def test_every_call_with_an_invalid_answer_is_named_once() -> None:
    thread = _Parks(_PURGE, _CONFIRM)
    await thread.post("first", _user("u1", "go"))
    answers = [_answer("c-confirm"), _APPROVED, _DENIED, _answer("c-confirm"), _CANCELLED]

    ids = ["int-c-confirm", "int-c-purge"]
    await _is_refused(thread, source="first", ids=ids, answers=answers)
