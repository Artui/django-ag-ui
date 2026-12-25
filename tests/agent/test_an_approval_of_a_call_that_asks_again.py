from __future__ import annotations

import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.contrib.store.models.stored_run import StoredRun
from django_spec_agents.contrib.store.models.stored_run_log import StoredRunLog
from django_spec_agents.contrib.store.models.stored_snapshot import StoredSnapshot
from django_spec_agents.contrib.store.models.stored_step_event import StoredStepEvent
from django_spec_agents.contrib.store.models.stored_tool_effect import StoredToolEffect
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_a_resume_that_answers_an_open_call import _answer, _asks, _Purges
from tests.agent.test_agui_view import _drain, _registry
from tests.agent.test_an_approval_posted_with_the_whole_thread import (
    _MOUNTS,
    _each_mount,
    _each_record,
    _refused,
)
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _route, _server
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.agent.test_resumed_history_through_the_view import _frames, _user, _user_named
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

_ASKED = _user("u1", "purge it")
_YES = _answer("c-1", approved=True)
_EDITED = _answer("c-1", approved=True, editedArgs={"target": "older"})


def _posted(target: str = "old") -> list[dict[str, Any]]:
    return [_ASKED, _asks("c-1", "confirm", {"target": target})]


class _Confirms(_Purges):
    """A thread whose tool asks again each time it is approved, until the ``asks``-th approval."""

    def __init__(self, user: Any, asks: int = 2, **options: Any) -> None:
        self.asks = asks
        self.again: Exception = ApprovalRequired()
        self.wiped: list[str] = []
        toolset = FunctionToolset([self.confirm])
        super().__init__(user, **{"toolsets": [toolset], **options})
        self.script = [[("confirm", {"target": "old"}, "c-1")]]

    async def _stream(self, messages: list[ModelMessage], info: Any) -> Any:
        ends = not self.script
        async for delta in super()._stream(messages, info):
            yield delta
        if ends:
            yield "done"

    def confirm(self, ctx: RunContext[Any], target: str) -> str:
        """Purge ``target``, asking first."""
        if not ctx.tool_call_approved:
            raise ApprovalRequired
        self.ran.append(target)
        if len(self.ran) < self.asks:
            raise self.again
        if self.fails == "confirm":
            raise PermissionDenied("no purge")
        return f"purged {target}"


async def _asked_again(mount: str, *answers: Any, **options: Any) -> _Confirms:
    """A thread whose call was approved once, by ``answers``, and is held again."""
    thread = _Confirms(await _user_named("approver"), **{**_MOUNTS[mount], **options})
    await thread.post("first", _ASKED)
    frames = await thread.post("second", *_posted(), answers=answers or [_YES])
    asked = [i["toolCallId"] for i in frames[-1]["outcome"]["interrupts"]]
    assert (asked, len(thread.ran)) == (["c-1"], 1)
    return thread


@_each_mount
async def test_it_runs_once_approved_again_and_then_no_more(mount: str) -> None:
    thread = await _asked_again(mount)

    response = await thread.answered("third", *_posted(), answers=[_YES])

    assert response.status_code == 200
    frames = _frames(await _drain(response))
    assert (frames[-1]["outcome"]["type"], thread.ran) == ("success", ["old", "old"])
    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


@pytest.mark.parametrize("target", ["old", "older"], ids=["as-streamed", "as-edited"])
@_each_mount
async def test_a_second_approval_runs_the_arguments_the_first_one_edited(
    mount: str, target: str
) -> None:
    thread = await _asked_again(mount, _EDITED)

    await _refused(thread, *_posted("all"), answers=[_YES], calls=["c-1"])
    frames = await thread.post("third", *_posted(target), answers=[_YES])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["older", "older"])
    await _refused(thread, *_posted(target), answers=[_YES], calls=["c-1"])


@_each_record
async def test_a_second_approval_can_edit_the_arguments_again(mount: str) -> None:
    thread = await _asked_again(mount, _EDITED)

    answer = _answer("c-1", approved=True, editedArgs={"target": "oldest"})
    await thread.post("third", *_posted(), answers=[answer])

    assert thread.ran == ["older", "oldest"]


@_each_record
async def test_a_call_that_asks_a_third_time_is_held_as_it_was_last_edited(mount: str) -> None:
    thread = await _asked_again(mount, _EDITED, asks=4)

    answer = _answer("c-1", approved=True, editedArgs={"target": "oldest"})
    await thread.post("third", *_posted("older"), answers=[answer])
    await thread.post("fourth", *_posted("older"), answers=[_YES])
    await _refused(thread, *_posted("all"), answers=[_YES], calls=["c-1"])
    await thread.post("fifth", *_posted("oldest"), answers=[_YES])

    assert thread.ran == ["older", "oldest", "oldest", "oldest"]


@_each_record
async def test_a_call_that_failed_once_approved_again_is_not_run_again(mount: str) -> None:
    thread = await _asked_again(mount)
    thread.fails = "confirm"
    frames = await thread.post("third", *_posted(), answers=[_YES])
    assert (frames[-1]["type"], len(thread.ran)) == ("RUN_ERROR", 2)
    thread.fails = None

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


@pytest.mark.parametrize("fails", ["confirm", None], ids=["failed", "ran"])
async def test_a_call_approved_by_a_resume_is_not_held_by_the_mark_it_came_with(
    fails: str | None,
) -> None:
    thread = _Confirms(await _user_named("approver"), asks=1, **_MOUNTS["steps"])
    await thread.post("first", _ASKED)
    thread.fails = fails
    frames = await thread.post("second", answers=[_YES], source="first")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR" if fails else "RUN_FINISHED", ["old"])
    thread.fails = None

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


@_each_record
async def test_a_call_that_then_waits_for_a_result_is_not_approved(mount: str) -> None:
    thread = _Confirms(await _user_named("approver"), **_MOUNTS[mount])
    thread.again = CallDeferred(kind="question")
    await thread.post("first", _ASKED)
    await thread.post("second", *_posted(), answers=[_YES])

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])
    assert thread.ran == ["old"]


async def _two_calls(
    mount: str, *answers: Any, asks: int, wipes: int = 1
) -> tuple[_Confirms, dict[str, Any]]:
    """A thread whose run held two calls, after ``answers`` to both, and the turn that made them."""
    thread = _Confirms(await _user_named("approver"), asks=asks, **_MOUNTS[mount])

    def wipe(ctx: RunContext[Any], target: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired
        thread.wiped.append(target)
        if len(thread.wiped) < wipes:
            raise ApprovalRequired
        return "wiped"

    toolset = FunctionToolset([thread.confirm, wipe])
    thread.view = DjangoAGUIView(_registry(), **{**thread.options, "toolsets": [toolset]})
    thread.script = [[("confirm", {"target": "old"}, "c-1"), ("wipe", {"target": "logs"}, "c-2")]]
    await thread.post("first", _ASKED)
    turn = _posted()[1]
    turn["toolCalls"] += _asks("c-2", "wipe", {"target": "logs"})["toolCalls"]
    await thread.post("second", _ASKED, turn, answers=answers)
    return thread, turn


@_each_record
async def test_only_the_call_that_asked_again_is_held(mount: str) -> None:
    yes = _answer("c-2", approved=True)
    thread, turn = await _two_calls(mount, _YES, yes, asks=2)
    assert (thread.ran, thread.wiped) == (["old"], ["logs"])

    await _refused(thread, _ASKED, turn, answers=[_YES, yes], calls=["c-2"])


@_each_record
async def test_each_of_two_calls_that_ask_again_runs_as_it_is_held(mount: str) -> None:
    yes = _answer("c-2", approved=True)
    thread, turn = await _two_calls(mount, _EDITED, yes, asks=2, wipes=2)

    await thread.post("third", _ASKED, turn, answers=[_YES, yes])

    assert (thread.ran, thread.wiped) == (["older", "older"], ["logs", "logs"])


async def test_an_edited_call_that_ran_beside_one_that_asks_again_reads_as_it_was_made() -> None:
    edited = _answer("c-2", approved=True, editedArgs={"target": "notes"})
    thread, _ = await _two_calls("both", _YES, edited, asks=2)

    await thread.post("third", answers=[_YES], source="second")

    made = [part for message in thread.seen[-1] for part in message.parts]
    calls = [part.args_as_dict() for part in made if part.part_kind == "tool-call"]
    assert (calls, thread.wiped) == ([{"target": "old"}, {"target": "logs"}], ["notes"])


@_each_record
async def test_another_call_made_under_the_id_is_held_as_the_model_made_it(mount: str) -> None:
    thread = _Confirms(await _user_named("approver"), asks=1, **_MOUNTS[mount])
    await thread.post("first", _ASKED)
    thread.script = [[("confirm", {"target": "all"}, "c-1")]]
    frames = await thread.post("second", *_posted(), answers=[_EDITED])
    assert (frames[-1]["outcome"]["type"], thread.ran) == ("interrupt", ["older"])
    result = {"id": "r1", "role": "tool", "toolCallId": "c-1", "content": "purged older"}
    again = {**_posted("all")[1], "id": "asks-again"}

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])
    await thread.post("third", *_posted(), result, again, answers=[_YES])

    assert thread.ran == ["older", "all"]


async def test_the_run_a_client_names_as_the_parent_is_no_record() -> None:
    thread = _Confirms(await _user_named("approver"), **_MOUNTS["runs"])
    await thread.post("first", _ASKED)
    await thread.post("second", *_posted(), answers=[_YES], parentRunId="elsewhere")
    started = await StoredRunEvent.objects.aget(event__runId="second", event__type="RUN_STARTED")
    assert started.event["input"]["parentRunId"] == "first"

    await thread.post("third", *_posted(), answers=[_YES])

    assert thread.ran == ["old", "old"]


async def test_a_log_of_a_run_on_another_thread_proves_nothing() -> None:
    thread = await _asked_again("runs")
    thread.script = [[("confirm", {"target": "all"}, "c-1")]]
    await thread.post("elsewhere", _ASKED, thread_id="t8")
    started = await StoredRunEvent.objects.aget(event__runId="second", event__type="RUN_STARTED")
    # As a release that logged the client's parentRunId could have kept it.
    started.event["input"]["parentRunId"] = "elsewhere"
    await started.asave()

    await _refused(thread, *_posted("all"), answers=[_YES], calls=["c-1"])

    started.event["input"]["parentRunId"] = "first"
    await started.asave()
    await thread.post("third", *_posted(), answers=[_YES])
    assert thread.ran == ["old", "old"]


async def test_the_parked_run_proves_its_own_call_where_its_log_holds_no_input() -> None:
    thread = _Confirms(await _user_named("approver"), asks=1, **_MOUNTS["runs"])
    await thread.post("first", _ASKED)
    started = await StoredRunEvent.objects.aget(event__runId="first", event__type="RUN_STARTED")
    # As a release before 0.85.0 logged it.
    del started.event["input"]
    await started.asave()

    await thread.post("second", *_posted(), answers=[_YES])

    assert thread.ran == ["old"]


@_each_record
async def test_edited_arguments_sent_as_null_keep_the_arguments_of_the_call(mount: str) -> None:
    thread = await _asked_again(mount, _answer("c-1", approved=True, editedArgs=None))

    await thread.post("third", *_posted(), answers=[_YES])

    assert thread.ran == ["old", "old"]


async def test_a_completed_run_with_no_snapshot_is_passed_over() -> None:
    thread = _Confirms(await _user_named("approver"), asks=1, **_MOUNTS["steps"])
    await thread.post("first", _ASKED)
    await thread.post("chat", _ASKED, _user("u2", "hello"))
    await StoredSnapshot.objects.filter(run_id="chat").adelete()

    await thread.post("second", *_posted(), answers=[_YES])

    assert thread.ran == ["old"]


async def test_a_call_held_again_outlives_the_step_records_of_the_run_that_made_it() -> None:
    thread = await _asked_again("steps")
    for model in (StoredRun, StoredSnapshot, StoredStepEvent, StoredToolEffect):
        await model.objects.filter(run_id="first").adelete()

    await thread.post("third", *_posted(), answers=[_YES])

    assert thread.ran == ["old", "old"]


async def test_a_call_held_again_is_proven_by_its_snapshot_once_the_logs_are_pruned() -> None:
    thread = await _asked_again("both")
    await StoredRunLog.objects.all().adelete()
    await StoredRunEvent.objects.all().adelete()

    await thread.post("third", *_posted(), answers=[_YES])

    assert thread.ran == ["old", "old"]


@pytest.mark.parametrize("pruned", ["first", "second"])
async def test_a_call_whose_log_was_pruned_is_no_longer_proven(pruned: str) -> None:
    thread = await _asked_again("runs", _EDITED)
    await StoredRunLog.objects.filter(run_id=pruned).adelete()
    await StoredRunEvent.objects.filter(event__runId=pruned).adelete()

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


@pytest.mark.parametrize("own", [True, False], ids=["its-own-run", "no-input"])
async def test_a_log_whose_start_names_no_earlier_run_proves_nothing(own: bool) -> None:
    thread = await _asked_again("runs")
    started = await StoredRunEvent.objects.aget(event__runId="second", event__type="RUN_STARTED")
    if own:
        started.event["input"]["parentRunId"] = "second"
    else:
        del started.event["input"]
    await started.asave()

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


async def test_an_approval_of_the_call_as_it_is_held_is_logged_as_sent() -> None:
    thread = await _asked_again("runs", _EDITED)
    await thread.post("third", *_posted("older"), answers=[_YES])

    started = await StoredRunEvent.objects.aget(event__runId="third", event__type="RUN_STARTED")

    assert started.event["input"]["resume"] == [_YES]


async def test_a_log_whose_run_did_not_approve_the_call_does_not_lead_to_another() -> None:
    thread = await _asked_again("runs")
    started = await StoredRunEvent.objects.aget(event__runId="second", event__type="RUN_STARTED")
    started.event["input"]["resume"] = [_answer("c-1", approved=False)]
    await started.asave()

    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


async def test_a_call_that_asks_again_on_a_worker_runs_there_as_edited() -> None:
    thread = _Confirms(None, asks=3)

    class _Late:
        def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    options = {name: thread.options[name] for name in ("model", "toolsets")}
    server = _server(_Model(), _Late(), **options)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    for run_id, answers in [("r1", []), ("r2", [_EDITED]), ("r3", [_YES]), ("r4", [_YES])]:
        messages = _posted() if answers else [_ASKED]
        body = _queued_body(run_id, messages=messages, tools=[], resume=answers)
        response = await _route(server, "endpoint")(_queued_post(body))
        assert response.status_code == 200
        await queue.work()

    assert thread.ran == ["older", "older", "older"]


async def test_a_malformed_second_approval_ends_in_an_error_and_runs_nothing() -> None:
    thread = await _asked_again("steps", _EDITED)

    malformed = {"interruptId": "int-c-1", "status": "resolved", "payload": "yes"}
    frames = await thread.post("third", *_posted(), answers=[malformed])

    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["older"])


async def test_an_anonymous_caller_whose_step_store_records_them_is_asked_twice() -> None:
    keeper = SimpleNamespace(user=await _user_named("keeper"))
    options: dict[str, Any] = {
        "run_store": DefaultRunStore(),
        "require_authenticated": False,
        "step_store": lambda _request: DefaultStepStore(keeper),
    }
    thread = _Confirms(AnonymousUser(), **options)
    await thread.post("first", _ASKED)
    await thread.post("second", *_posted(), answers=[_EDITED])

    await thread.post("third", *_posted(), answers=[_YES])

    assert thread.ran == ["older", "older"]
    await _refused(thread, *_posted(), answers=[_YES], calls=["c-1"])


async def test_the_model_and_the_thread_keep_the_arguments_the_model_gave() -> None:
    thread = await _asked_again("both", _EDITED)
    await thread.post("third", *_posted(), answers=[_YES])

    calls = [part for message in thread.seen[-1] for part in message.parts]
    assert [part.args for part in calls if part.part_kind == "tool-call"] == ['{"target": "old"}']
    kept = [call for message in thread.row for call in message.get("toolCalls", [])]
    assert [json.loads(call["function"]["arguments"]) for call in kept] == [{"target": "old"}]
