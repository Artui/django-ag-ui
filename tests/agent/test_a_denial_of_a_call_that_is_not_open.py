from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.contrib.store.models.stored_run_log import StoredRunLog
from django_spec_agents.contrib.store.models.stored_snapshot import StoredSnapshot
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import RUN_LEASE
from tests.agent.test_a_resume_approves_only_a_held_call import (
    _ASK,
    _CONFIRM,
    _each_start,
    _Parks,
    _result,
)
from tests.agent.test_a_resume_approves_only_a_held_call import _PURGE as _PARKED_PURGE
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _BROWSER,
    _PICKED,
    _PURGE,
    _answer,
    _asks,
    _exchange,
    _Purges,
)
from tests.agent.test_agui_view import _drain
from tests.agent.test_an_approval_of_a_call_that_asks_again import _EDITED, _asked_again, _posted
from tests.agent.test_an_approval_posted_with_the_whole_thread import (
    _MOUNTS,
    _POSTED,
    _each_mount,
    _each_record,
    _refused,
    _thread,
)
from tests.agent.test_queued_browser_start import _post
from tests.agent.test_resumed_history_through_the_view import _frames, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_CONFIRMED = _answer("c-confirm", approved=True)
_DENIED = _answer("c-purge", approved=False)
_CANCELLED = {"interruptId": "int-c-purge", "status": "cancelled"}
_each_denial = pytest.mark.parametrize("denial", [_DENIED, _CANCELLED], ids=["denied", "cancelled"])


def _together(*calls: dict[str, Any]) -> dict[str, Any]:
    return {**calls[0], "toolCalls": [made for call in calls for made in call["toolCalls"]]}


_BOTH = _together(_asks("c-confirm", "confirm", {}), _asks("c-purge", "purge", {"target": "old"}))
_WITH_PICK = _together(_POSTED[1], _asks("c-pick", "pick", {}))
_OPEN = [_user("u1", "go"), _asks("c-purge", "purge", {"target": "old"})]
_TOLD = ("result", "c-purge", "Cancelled by user.")


class _Stalls(_Purges):
    """``stalls`` once, so that the run which tells the model something times out unanswered."""

    stalls = False

    async def _stream(self, messages: Any, info: Any) -> Any:
        if self.stalls:
            self.stalls = False
            await asyncio.sleep(60)
        async for part in super()._stream(messages, info):
            yield part


async def _taken(thread: _Purges, *messages: Any, **options: Any) -> list[dict[str, Any]]:
    """Post a request that has to be taken, and run it to its end."""
    response = await thread.answered(*messages, **options)
    assert response.status_code == 200
    return _frames(await _drain(response))


async def _is_idle_with_nothing_waiting(user: Any, reason: RunEndReason | None) -> None:
    state = await DefaultRunStore().get("t1", request=SimpleNamespace(user=user))
    assert state is not None
    ended = (state.status, state.reason, state.active_run_id, state.waiting)
    assert ended == (ThreadRunStatus.IDLE, reason, None, ())


async def _one_held_again() -> _Parks:
    """A thread that waits on ``c-confirm``, asked again, beside ``c-purge``, which ran."""
    thread = _Parks(_CONFIRM, _PARKED_PURGE)
    await thread.post("first", _user("u1", "go"))
    both = [_CONFIRMED, _answer("c-purge", approved=True)]
    await thread.post("second", source="first", answers=both)
    assert sorted(thread.ran) == ["confirm", "old"]
    parked = (ThreadRunStatus.WAITING, "second", None, {"c-confirm": "approval"})
    assert await thread.parked() == parked
    return thread


async def _is_refused(thread: _Parks, *messages: Any, **options: Any) -> None:
    """Post an answer that has to run and queue nothing, and leave the park as it was."""
    before = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))

    response = await thread.post("refused", *messages, **options)

    after = (await thread.parked(), list(thread.ran), len(thread.seen), len(thread.queue.enqueued))
    assert after == before
    assert response is not None and response.status_code == 404
    assert json.loads(response.content) == {
        "error": "no call is held for that answer",
        "calls": ["c-purge"],
        "thread_id": "t1",
    }


@_each_denial
@_each_start
async def test_a_resume_that_denies_a_call_that_ran_leaves_the_held_one_open(
    denial: dict[str, Any], queued: bool
) -> None:
    thread = await _one_held_again()

    await _is_refused(thread, source="second", answers=[_CONFIRMED, denial], queued=queued)

    refused = await thread.post("third", source="second", answers=[_CONFIRMED], queued=queued)
    assert (refused, sorted(thread.ran)) == (None, ["confirm", "confirm", "old"])
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


@pytest.mark.parametrize("told", [True, False], ids=["with-its-result", "without-its-result"])
@_each_denial
@_each_start
async def test_a_posted_thread_that_denies_a_call_that_ran_leaves_the_held_one_open(
    denial: dict[str, Any], told: bool, queued: bool
) -> None:
    thread = await _one_held_again()
    asked = [_user("u1", "go"), _BOTH]
    ran = _result("c-purge", "purged old")

    posted = [*asked, ran] if told else asked
    await _is_refused(thread, *posted, answers=[_CONFIRMED, denial], queued=queued)

    refused = await thread.post("third", *asked, ran, answers=[_CONFIRMED], queued=queued)
    assert (refused, sorted(thread.ran)) == (None, ["confirm", "confirm", "old"])
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


@_each_start
@pytest.mark.parametrize("resumes", [True, False], ids=["resume", "whole-thread"])
async def test_a_question_can_be_denied_beside_an_approval(resumes: bool, queued: bool) -> None:
    thread = _Parks(_PARKED_PURGE, _ASK)
    await thread.post("first", _user("u1", "go"))
    answers = [_answer("c-purge", approved=True), _answer("c-ask", approved=False, reason="skip")]
    asks = _together(_asks("c-purge", "purge", {"target": "old"}), _asks("c-ask", "ask", {}))
    posted = {"source": "first"} if resumes else {}
    messages = [] if resumes else [_user("u1", "go"), asks]

    refused = await thread.post("second", *messages, answers=answers, queued=queued, **posted)

    assert (refused, thread.ran) == (None, ["old"])
    assert ("result", "c-ask", "skip") in _exchange(thread.seen[-1])


@_each_denial
@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_denial_of_a_call_that_ran_is_refused(mount: str, denial: dict[str, Any]) -> None:
    thread = await _thread(mount)
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]

    await _refused(thread, *_POSTED, answers=[denial])


@_each_denial
async def test_a_denial_of_a_call_that_ran_is_taken_with_only_a_run_store(
    denial: dict[str, Any],
) -> None:
    thread = await _thread("runs")
    await thread.post("second", *_POSTED, answers=[_APPROVED])

    frames = await _taken(thread, "third", *_POSTED, answers=[denial])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _exchange(thread.seen[-1])[-1][:2] == ("result", "c-purge")


async def test_a_waiting_thread_refuses_a_denial_of_another_call_with_only_a_run_store() -> None:
    thread = await _thread("runs")
    other = {"interruptId": "int-c-other", "status": "cancelled"}

    await _refused(thread, *_POSTED, answers=[_APPROVED, other], calls=["c-other"])

    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_prompt_posted_with_a_refused_denial_is_neither_read_nor_stored(mount: str) -> None:
    thread = await _thread(mount)
    await thread.post("second", *_POSTED, answers=[_APPROVED])

    await _refused(thread, *_POSTED, _user("u2", "and the logs?"), answers=[_CANCELLED])


@pytest.mark.parametrize("resumes", [True, False], ids=["resume", "whole-thread"])
@pytest.mark.parametrize("first", [_CANCELLED, _APPROVED], ids=["a-denial", "an-approval"])
async def test_a_call_whose_queued_answer_was_stopped_can_still_be_denied(
    first: dict[str, Any], resumes: bool
) -> None:
    thread = _Parks(_PARKED_PURGE)
    await thread.post("first", _user("u1", "go"))
    work = thread.queue.work

    async def stopped_before_the_worker_takes_it_up() -> None:
        assert await thread.server.request_cancel("t1", request=_post(b"{}"))
        await work()

    thread.queue.work = stopped_before_the_worker_takes_it_up
    posted = {"source": "first"} if resumes else {}
    await thread.post("second", *([] if resumes else _OPEN), answers=[first], queued=True, **posted)
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})
    assert (thread.ran, len(thread.seen)) == ([], 1)

    refused = await thread.post("third", *_OPEN, answers=[_CANCELLED])

    assert (refused, thread.ran) == (None, [])
    assert _exchange(thread.seen[-1])[-1] == _TOLD
    stored = await DefaultConversationStore().load("t1", request=_post(b"{}"))
    assert stored is not None
    assert [m["role"] for m in stored.messages[-2:]] == ["tool", "assistant"]


@pytest.mark.parametrize("mount", ["runs", "both"])
async def test_a_denial_whose_run_timed_out_can_be_sent_again(mount: str) -> None:
    user = await _user_named("approver")
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=0.5)
    thread = _Stalls(user, _PURGE, config=config, **_MOUNTS[mount])
    await thread.post("first", _user("u1", "purge it"))
    thread.stalls = True
    await thread.post("second", *_POSTED, answers=[_CANCELLED])
    assert (thread.stalls, len(thread.seen)) == (False, 2)
    await _is_idle_with_nothing_waiting(user, RunEndReason.TIMED_OUT)

    frames = await _taken(thread, "third", *_POSTED, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])
    assert _exchange(thread.seen[-1])[-1] == _TOLD
    assert [row["role"] for row in thread.row[-2:]] == ["tool", "assistant"]


@_each_record
async def test_a_call_a_prompt_was_typed_past_can_still_be_denied(mount: str) -> None:
    thread = await _thread(mount)
    typed = [*_POSTED, _user("u2", "what is in there?")]
    frames = await thread.post("second", *typed)
    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])

    frames = await _taken(thread, "third", *typed, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])
    assert ("result", "c-purge", "Cancelled by user.") in _exchange(thread.seen[-1])


@pytest.mark.parametrize("mount", ["runs", "both"])
async def test_a_browser_call_can_be_cancelled_from_a_page_that_does_not_send_that_tool(
    mount: str,
) -> None:
    thread = await _thread(mount, _BROWSER)
    await _is_idle_with_nothing_waiting(thread.options["get_user"](None), None)
    posted = [_POSTED[0], _asks("c-pick", "pick", {})]
    cancelled = {"interruptId": "int-c-pick", "status": "cancelled"}

    frames = await _taken(thread, "second", *posted, answers=[cancelled], tools=[])

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-pick", "Cancelled by user.")


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_denial_of_a_call_that_ran_is_refused_though_the_model_never_answered_it(
    mount: str,
) -> None:
    thread = await _thread(mount)
    thread.script = [None]
    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])

    await _refused(thread, *_POSTED, answers=[_CANCELLED])


@_each_mount
async def test_a_denial_the_model_never_answered_can_be_sent_again(mount: str) -> None:
    thread = await _thread(mount)
    thread.script = [None]
    frames = await thread.post("second", *_POSTED, answers=[_CANCELLED])
    assert frames[-1]["type"] == "RUN_ERROR"

    frames = await thread.post("third", *_POSTED, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", "Cancelled by user.")


@_each_record
async def test_a_denied_call_may_share_the_id_of_one_that_ran(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount])
    thread.script = [[("look", {}, "c-purge")], [_PURGE]]
    await thread.post("first", _user("u1", "purge it"))

    frames = await thread.post("second", *_POSTED, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])


async def test_a_call_held_again_that_its_log_does_not_prove_can_still_be_denied() -> None:
    thread = await _asked_again("runs")
    await StoredRunLog.objects.filter(run_id="first").adelete()
    await StoredRunEvent.objects.filter(event__runId="first").adelete()
    yes, no = _answer("c-1", approved=True), _answer("c-1", approved=False, reason="keep them")
    await _refused(thread, *_posted(), answers=[yes], calls=["c-1"])

    frames = await thread.post("third", *_posted(), answers=[no])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-1", "keep them")


async def test_a_denial_of_a_held_call_is_logged_as_sent() -> None:
    thread = await _asked_again("runs", _EDITED)
    denial = _answer("c-1", approved=False)
    await thread.post("third", *_posted("old"), answers=[denial])

    started = await StoredRunEvent.objects.aget(event__runId="third", event__type="RUN_STARTED")

    assert started.event["input"]["resume"] == [denial]


async def test_a_call_held_with_no_record_of_what_it_waits_on_can_still_be_denied() -> None:
    thread = await _thread("steps")
    async for snapshot in StoredSnapshot.objects.all():
        for message in snapshot.messages:
            message["metadata"] = None
        await snapshot.asave()
    await _refused(thread, *_POSTED)

    frames = await thread.post("second", *_POSTED, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])


@pytest.mark.parametrize("source", ["first", None], ids=["resume", "whole-thread"])
async def test_a_call_the_browser_was_asked_for_can_be_cancelled_beside_an_approval(
    source: str | None,
) -> None:
    thread = await _thread("both", _PURGE, _BROWSER)
    owner = SimpleNamespace(user=thread.options["get_user"](None))
    state = await DefaultRunStore().get("t1", request=owner)
    assert state is not None and [call.tool_call_id for call in state.waiting] == ["c-purge"]
    cancelled = {"interruptId": "int-c-pick", "status": "cancelled"}

    posted = [] if source else [_POSTED[0], _WITH_PICK]
    frames = await thread.post("second", *posted, answers=[_APPROVED, cancelled], source=source)

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-pick", "Cancelled by user.")


async def test_a_browser_call_posted_with_its_result_cannot_be_cancelled_too() -> None:
    thread = await _thread("both", _PURGE, _BROWSER)
    cancelled = {"interruptId": "int-c-pick", "status": "cancelled"}

    posted = [_POSTED[0], _WITH_PICK, _PICKED]
    await _refused(thread, *posted, answers=[_APPROVED, cancelled], calls=["c-pick"])

    await thread.post("second", *posted, answers=[_APPROVED])
    assert thread.ran == ["old"]


@_each_mount
async def test_a_denial_is_taken_where_no_store_records_the_caller(mount: str) -> None:
    thread = _Purges(AnonymousUser(), require_authenticated=False, **_MOUNTS[mount])
    thread.script = [[_PURGE]]
    await thread.post("first", _POSTED[0])
    await thread.post("second", *_POSTED, answers=[_APPROVED])

    frames = await thread.post("third", *_POSTED, answers=[_CANCELLED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])


@pytest.mark.parametrize("answer", [_CANCELLED, _APPROVED], ids=["denial", "approval"])
async def test_an_answer_posted_while_the_thread_runs_is_told_which_run_holds_it(
    answer: dict[str, Any],
) -> None:
    thread = await _thread("both")
    owner = SimpleNamespace(user=thread.options["get_user"](None))
    claim = await DefaultRunStore().claim("t1", "rival", request=owner, lease=RUN_LEASE)
    assert claim.claimed

    response = await thread.answered("second", *_POSTED, answers=[answer])

    assert (response.status_code, json.loads(response.content)["run_id"]) == (409, "rival")


@pytest.mark.parametrize("mount", ["runs", "steps"])
async def test_a_denial_in_a_thread_whose_records_show_nothing_is_taken(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount])
    thread.script = []

    if mount == "steps":
        await thread.post("first", _user("u1", "hello"))
        await StoredSnapshot.objects.all().adelete()
    await thread.post("second", *_POSTED, answers=[_CANCELLED])

    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", "Cancelled by user.")
