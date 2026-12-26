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
_DENIED = _answer("c-purge", approved=False, reason="keep them")
_CANCELLED = {"interruptId": "int-c-purge", "status": "cancelled"}
_each_answer = pytest.mark.parametrize(
    ("answer", "ran", "told"),
    [
        (_APPROVED, ["old"], "purged old"),
        (_DENIED, [], "keep them"),
        (_CANCELLED, [], "Cancelled by user."),
    ],
    ids=["approved", "denied", "cancelled"],
)


def _bare(answer: dict[str, Any]) -> dict[str, Any]:
    return {**answer, "interruptId": answer["interruptId"].removeprefix("int-")}


async def _is_refused(
    thread: _Parks, *messages: Any, ids: list[str] | None = None, **options: Any
) -> None:
    """Post an answer that has to run and queue nothing, and leave the park as it was."""
    before = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))

    response = await thread.post("refused", *messages, **options)

    after = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))
    assert after == before
    assert after[0][0] is ThreadRunStatus.WAITING
    assert response is not None and response.status_code == 400
    assert json.loads(response.content) == {
        "error": "an interruptId in resume does not start with 'int-'",
        "interrupt_ids": ids or ["c-purge"],
        "thread_id": "t1",
    }


@_each_answer
@_each_start
async def test_a_resume_whose_answer_lacks_the_prefix_leaves_the_call_open(
    answer: dict[str, Any], ran: list[str], told: str, queued: bool
) -> None:
    thread = _Parks(_PURGE)
    await thread.post("first", _user("u1", "go"))

    await _is_refused(thread, source="first", answers=[_bare(answer)], queued=queued)

    refused = await thread.post("second", source="first", answers=[answer], queued=queued)
    assert (refused, thread.ran) == (None, ran)
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", told)
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_answer
@_each_start
async def test_a_posted_thread_whose_answer_lacks_the_prefix_leaves_the_call_open(
    answer: dict[str, Any], ran: list[str], told: str, queued: bool
) -> None:
    thread = _Parks(_PURGE)
    asked = [_user("u1", "go"), _asks("c-purge", "purge", {"target": "old"})]
    await thread.post("first", asked[0])

    await _is_refused(thread, *asked, answers=[_bare(answer)], queued=queued)

    refused = await thread.post("second", *asked, answers=[answer], queued=queued)
    assert (refused, thread.ran) == (None, ran)
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", told)
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_start
@pytest.mark.parametrize("resumes", [True, False], ids=["resume", "whole-thread"])
async def test_one_answer_without_the_prefix_refuses_the_correct_one_beside_it(
    resumes: bool, queued: bool
) -> None:
    thread = _Parks(_PURGE, _CONFIRM)
    await thread.post("first", _user("u1", "go"))
    calls = [_asks("c-purge", "purge", {"target": "old"}), _asks("c-confirm", "confirm", {})]
    both = {**calls[0], "toolCalls": [made for call in calls for made in call["toolCalls"]]}
    posted = [] if resumes else [_user("u1", "go"), both]
    source = {"source": "first"} if resumes else {}
    skipped = _answer("c-confirm", approved=False, reason="skip")

    answers = [_APPROVED, _bare(skipped)]
    await _is_refused(thread, *posted, ids=["c-confirm"], answers=answers, queued=queued, **source)

    answers = [_APPROVED, skipped]
    refused = await thread.post("second", *posted, answers=answers, queued=queued, **source)
    assert (refused, thread.ran) == (None, ["old"])
    assert ("result", "c-confirm", "skip") in _exchange(thread.seen[-1])


async def test_every_answer_without_the_prefix_is_named_as_it_was_sent() -> None:
    thread = _Parks(_PURGE, _CONFIRM)
    await thread.post("first", _user("u1", "go"))
    answers = [_bare(_CANCELLED), {"interruptId": "INT-c-confirm", "status": "cancelled"}]

    await _is_refused(thread, source="first", ids=["c-purge", "INT-c-confirm"], answers=answers)


async def test_a_call_id_that_starts_with_the_prefix_is_answered_with_a_second_one() -> None:
    thread = _Parks(("purge", {"target": "old"}, "int-7"))
    await thread.post("first", _user("u1", "go"))

    refused = await thread.post("second", source="first", answers=[_answer("int-7", approved=True)])

    assert (refused, thread.ran) == (None, ["old"])
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_mount
async def test_every_mount_refuses_an_answer_without_the_prefix(mount: str) -> None:
    thread = await _thread(mount)
    asked = len(thread.seen)

    response = await thread.answered("refused", *_POSTED, answers=[_bare(_APPROVED)])

    assert (response.status_code, thread.ran, len(thread.seen)) == (400, [], asked)
    assert json.loads(response.content)["interrupt_ids"] == ["c-purge"]
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]
