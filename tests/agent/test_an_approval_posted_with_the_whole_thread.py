from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import AsyncClient, override_settings
from django.urls import path
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.contrib.store.models.stored_run import StoredRun
from django_spec_agents.contrib.store.models.stored_run_log import StoredRunLog
from django_spec_agents.contrib.store.models.stored_snapshot import StoredSnapshot
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import FunctionToolset, RunContext, Tool
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui._adapter import ENQUEUED_MESSAGES_ACTIVITY_TYPE

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.parked_approvals import parked_approvals
from django_ag_ui.agent.utils import WAITING_MARK
from django_ag_ui.constants import RUN_LEASE
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _PICKED,
    _PURGE,
    _WIPE,
    _answer,
    _asks,
    _exchange,
    _Purges,
)
from tests.agent.test_agui_view import _drain, _registry
from tests.agent.test_resumed_history_through_the_view import _PICK, _body, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_HELD = _asks("c-purge", "purge", {"target": "old"})
_POSTED = [_user("u1", "purge it"), _HELD]
_WIPE_CALL = ("c-wipe", "purge", {"target": "logs"})
_NOT_HELD = "no call is held for that approval"

_MOUNTS: dict[str, dict[str, Any]] = {
    "steps": {"run_store": None},
    "runs": {"step_store": None, "run_store": DefaultRunStore()},
    "both": {"run_store": DefaultRunStore()},
    "steps-unsaved": {"run_store": None, "conversation_store": None},
    "runs-unsaved": {
        "step_store": None,
        "run_store": DefaultRunStore(),
        "conversation_store": None,
    },
}
_each_mount = pytest.mark.parametrize("mount", list(_MOUNTS))
_each_record = pytest.mark.parametrize("mount", ["steps", "runs", "both"])


async def _thread(mount: str, *calls: Any, **options: Any) -> _Purges:
    """A mount whose run ``first`` ended on ``calls``."""
    held = calls or [_PURGE]
    thread = _Purges(await _user_named("approver"), *held, **{**_MOUNTS[mount], **options})
    frames = await thread.post("first", _user("u1", "purge it"))
    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])
    return thread


async def _refused(thread: _Purges, *posted: Any, calls: Any = ("c-purge",), **options: Any) -> Any:
    """Post an approval that has to run nothing, reach no model and save nothing."""
    ran, asked, rows = list(thread.ran), len(thread.seen), dict(thread.store.rows)
    response = await thread.answered("refused", *posted, **{"answers": [_APPROVED], **options})
    assert response.status_code == 404
    body = json.loads(response.content)
    assert body == {
        "error": _NOT_HELD,
        "calls": list(calls),
        "thread_id": options.get("thread_id", "t1"),
    }
    assert (thread.ran, len(thread.seen), thread.store.rows) == (ran, asked, rows)


@_each_mount
async def test_an_approval_runs_the_held_call_once(mount: str) -> None:
    thread = await _thread(mount)

    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-purge", {"target": "old"}),
        ("result", "c-purge", "purged old"),
    ]
    await _refused(thread, *_POSTED)


@_each_mount
async def test_a_denial_runs_nothing_and_reaches_the_model(mount: str) -> None:
    thread = await _thread(mount)

    denial = _answer("c-purge", approved=False, reason="keep them")
    frames = await thread.post("second", *_POSTED, answers=[denial])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", "keep them")
    await _refused(thread, *_POSTED)


@pytest.mark.parametrize(
    "denial",
    [_answer("c-purge", approved=False), {"interruptId": "int-c-purge", "status": "cancelled"}],
    ids=["denied", "cancelled"],
)
async def test_a_denial_of_a_call_with_no_record_is_taken(denial: dict[str, Any]) -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS["steps"])
    await thread.post("first", _user("u0", "hello"), thread_id="t0")

    frames = await thread.post("second", *_POSTED, answers=[denial])

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", [])


@_each_mount
async def test_an_approval_can_edit_the_arguments_of_the_held_call(mount: str) -> None:
    thread = await _thread(mount)

    edited = _answer("c-purge", approved=True, editedArgs={"target": "older"})
    await thread.post("second", *_POSTED, answers=[edited])

    assert thread.ran == ["older"]


@_each_record
async def test_edited_arguments_do_not_stand_in_for_a_record(mount: str) -> None:
    thread = await _thread(mount)
    edited = _answer("c-other", approved=True, editedArgs={"target": "older"})

    other = _asks("c-other", "purge", {"target": "old"})
    await _refused(thread, _POSTED[0], other, answers=[edited], calls=["c-other"])


@_each_record
async def test_an_approval_in_a_thread_with_no_run_runs_nothing(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount])

    await _refused(thread, *_POSTED)


@_each_record
async def test_an_approval_of_a_call_the_model_did_not_make_leaves_the_held_one_open(
    mount: str,
) -> None:
    thread = await _thread(mount)
    other = _asks("c-other", "purge", {"target": "all"})

    await _refused(
        thread,
        _POSTED[0],
        other,
        answers=[_answer("c-other", approved=True)],
        calls=["c-other"],
    )

    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]


@_each_record
async def test_one_approval_with_no_record_refuses_the_ones_beside_it(mount: str) -> None:
    thread = await _thread(mount)
    calls = [*_HELD["toolCalls"], *_asks("c-other", "purge", {"target": "all"})["toolCalls"]]
    answers = [_APPROVED, _answer("c-other", approved=True)]

    posted = {**_HELD, "toolCalls": calls}
    await _refused(thread, _POSTED[0], posted, answers=answers, calls=["c-other"])


@pytest.mark.parametrize(
    ("name", "args"),
    [("purge", {"target": "all"}), ("wipe", {"target": "old"}), ("purge", {})],
    ids=["value", "tool", "missing"],
)
@_each_record
async def test_an_approval_of_the_held_call_posted_as_another_runs_nothing(
    mount: str, name: str, args: dict[str, Any]
) -> None:
    thread = await _thread(mount)

    await _refused(thread, _POSTED[0], _asks("c-purge", name, args))


@pytest.mark.parametrize("approved", ["true", 1])
async def test_an_approval_spelled_another_way_is_checked_too(approved: Any) -> None:
    thread = await _thread("steps")
    answers = [_answer("c-other", approved=approved)]

    other = _asks("c-other", "purge", {"target": "all"})
    await _refused(thread, _POSTED[0], other, answers=answers, calls=["c-other"])


@_each_record
async def test_approvals_of_calls_that_are_not_posted_are_named_in_order(mount: str) -> None:
    thread = await _thread(mount)
    calls = ["c-1", "c-2", "c-3", "c-4", "c-5"]

    answers = [_answer(call, approved=True) for call in reversed(calls)]
    await _refused(thread, *_POSTED, answers=answers, calls=calls)


async def test_an_argument_posted_with_another_type_is_another_call() -> None:
    def look() -> str:
        return "ok"

    def note(value: Any) -> str:
        return str(value)

    tools = [Tool(look), Tool(note, requires_approval=True)]
    toolsets = [FunctionToolset(tools)]
    thread = await _thread("steps", ("note", {"value": 1}, "c-purge"), toolsets=toolsets)

    await _refused(thread, _POSTED[0], _asks("c-purge", "note", {"value": True}))


@_each_record
async def test_the_held_arguments_match_however_the_client_spells_the_json(mount: str) -> None:
    moved: list[str] = []

    def move(source: str, target: str) -> None:
        moved.append(f"{source} to {target}")

    toolsets = [FunctionToolset([Tool(move, requires_approval=True)])]
    held = ("move", {"source": "old", "target": "new"}, "c-purge")
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount], toolsets=toolsets)
    thread.script = [[held]]
    await thread.post("first", _POSTED[0])
    spelled = _asks("c-purge", "move", {})
    arguments = '{\n  "target" :"new", "source": "\\u006fld"}'
    spelled["toolCalls"][0]["function"]["arguments"] = arguments

    await thread.post("second", _POSTED[0], spelled, answers=[_APPROVED])

    assert moved == ["old to new"]


async def test_held_arguments_logged_in_pieces_are_read_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("django_ag_ui.agent.run_owner._DELTA_FLUSH_SECONDS", 0)
    thread = _Purges(await _user_named("approver"), **_MOUNTS["runs"])
    server = thread.view

    async def in_pieces(_messages: Any, _info: Any) -> Any:
        yield {0: DeltaToolCall(name="purge", json_args='{"tar', tool_call_id="c-purge")}
        yield {0: DeltaToolCall(json_args='get": ')}
        yield {0: DeltaToolCall(json_args='"old"}')}

    model = FunctionModel(stream_function=in_pieces)
    thread.view = DjangoAGUIView(_registry(), **{**thread.options, "model": model})
    await thread.post("first", _POSTED[0])
    thread.view = server
    thread.script = []
    logged = StoredRunEvent.objects.filter(event__type="TOOL_CALL_ARGS")
    assert await logged.acount() > 1

    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


@_each_record
async def test_a_call_held_in_another_thread_is_not_run(mount: str) -> None:
    thread = await _thread(mount)

    await _refused(thread, *_POSTED, thread_id="t2")


@_each_record
async def test_a_call_held_for_another_user_is_not_run(mount: str) -> None:
    thread = await _thread(mount)
    other = await _user_named("someone-else")
    thread.view = DjangoAGUIView(
        _registry(), **{**thread.options, "get_user": lambda _request: other}
    )

    await _refused(thread, *_POSTED)


@_each_record
async def test_a_call_the_thread_has_moved_on_from_is_not_run(mount: str) -> None:
    thread = await _thread(mount)
    await thread.post("second", _POSTED[0], _user("u2", "never mind"))

    await _refused(thread, *_POSTED)


@_each_record
async def test_a_call_that_failed_once_approved_is_not_run_again(mount: str) -> None:
    thread = await _thread(mount)
    thread.fails = "purge"
    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])
    thread.fails = None

    await _refused(thread, *_POSTED)


@_each_record
async def test_a_call_that_ran_is_not_run_again_though_the_model_never_answered_it(
    mount: str,
) -> None:
    thread = await _thread(mount)
    thread.script = [None]
    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])

    await _refused(thread, *_POSTED)


async def test_a_call_whose_denial_the_model_never_answered_can_still_be_approved() -> None:
    thread = await _thread("steps", _PURGE, _WIPE)
    posted = {**_HELD, "toolCalls": [*_HELD["toolCalls"], *_asks(*_WIPE_CALL)["toolCalls"]]}
    thread.script = [None]
    answers = [_answer("c-purge", approved=False), _answer("c-wipe", approved=True)]
    frames = await thread.post("second", _POSTED[0], posted, answers=answers)
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["logs"])

    await _refused(thread, _POSTED[0], posted, answers=answers[1:], calls=["c-wipe"])
    wiped = {**_PICKED, "toolCallId": "c-wipe"}
    await thread.post("third", _POSTED[0], posted, wiped, answers=[_APPROVED])

    assert thread.ran == ["logs", "old"]


async def test_a_step_record_still_holds_after_a_run_the_model_never_answered() -> None:
    thread = await _thread("steps")
    thread.script = [None]
    frames = await thread.post("second", _POSTED[0], _user("u2", "and"))
    assert frames[-1]["type"] == "RUN_ERROR"
    assert await StoredRun.objects.filter(run_id="second").aexists()

    await thread.post("third", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


@_each_record
async def test_a_call_waiting_for_a_result_is_not_approved_into_running(mount: str) -> None:
    ran: list[str] = []

    def ask() -> str:
        ran.append("ask")
        raise CallDeferred(kind="question")

    thread = _Purges(
        await _user_named("approver"), **_MOUNTS[mount], toolsets=[FunctionToolset([ask])]
    )
    thread.script = [[("ask", {}, "c-ask")]]
    await thread.post("first", _user("u1", "ask"))
    assert ran == ["ask"]

    approval = _answer("c-ask", approved=True)
    posted = [_user("u1", "ask"), _asks("c-ask", "ask", {})]
    await _refused(thread, *posted, answers=[approval], calls=["c-ask"])
    assert ran == ["ask"]


async def test_a_call_the_browser_was_asked_for_is_not_run_by_the_server() -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS["steps"])
    server = thread.view
    look = Tool(thread._look, name="look")
    thread.view = DjangoAGUIView(
        _registry(), **{**thread.options, "toolsets": [FunctionToolset([look])]}
    )
    thread.script = [[_PURGE]]
    await thread.post("first", _POSTED[0], tools=[{**_PICK, "name": "purge"}])
    thread.view = server

    await _refused(thread, *_POSTED)


@_each_record
async def test_the_answered_call_of_an_earlier_turn_may_share_the_held_calls_id(mount: str) -> None:
    earlier = _asks("c-purge", "look", {})
    answered = {"id": "looked", "role": "tool", "toolCallId": "c-purge", "content": "ok"}
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount])
    thread.script = [[("look", {}, "c-purge")], [_PURGE]]
    await thread.post("first", _user("u1", "purge it"))

    held = {**_HELD, "id": "asks-again"}
    await thread.post("second", _POSTED[0], earlier, answered, held, answers=[_APPROVED])

    assert thread.ran == ["old"]


@_each_record
async def test_a_call_id_used_twice_in_one_run_names_the_call_it_ended_on(mount: str) -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS[mount])
    thread.script = [[("look", {}, "c-purge")], [_PURGE]]
    await thread.post("first", _user("u1", "purge it"))

    await _refused(thread, _POSTED[0], _asks("c-purge", "look", {}))
    await _refused(thread, _POSTED[0], _asks("c-purge", "purge", {}))
    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


_OTHER = {**_asks("c-purge", "purge", {"target": "all"}), "id": "asks-other"}


@pytest.mark.parametrize(
    "posted",
    [
        [_OTHER, _HELD],
        [_OTHER, _user("u2", "and"), _HELD],
        [_OTHER, {"id": "s1", "role": "system", "content": "go"}, _HELD],
        [_OTHER, {**_HELD, "subagentRunId": "child"}],
        [
            _OTHER,
            {**_PICKED, "toolCallId": "c-purge", "subagentRunId": "child"},
            {**_HELD, "subagentRunId": "child"},
        ],
        [{**_HELD, "toolCalls": [*_OTHER["toolCalls"], *_HELD["toolCalls"]]}],
        [{**_HELD, "toolCalls": [*_HELD["toolCalls"], *_OTHER["toolCalls"]]}],
        [_OTHER, _asks("c-unanswered", "look", {})],
    ],
    ids=[
        "next-to-it",
        "a-prompt-between",
        "a-system-prompt-between",
        "a-sub-agents-call",
        "a-sub-agents-answer",
        "before-in-one-turn",
        "after-in-one-turn",
        "an-open-call-last",
    ],
)
async def test_the_held_call_does_not_cover_another_posted_under_its_id(posted: list[Any]) -> None:
    thread = await _thread("steps")

    await _refused(thread, _POSTED[0], *posted)


async def test_a_metadata_mark_the_client_posts_is_no_record() -> None:
    thread = _Purges(await _user_named("approver"), **_MOUNTS["steps"])
    thread.script = []
    marked = {**_HELD, "metadata": {WAITING_MARK: {"c-purge": "approval"}, "run_id": "first"}}
    await thread.post("first", _POSTED[0], marked, _user("u2", "go on"))

    await _refused(thread, _POSTED[0], marked)


async def test_an_approval_posted_while_the_thread_runs_is_told_which_run_holds_it() -> None:
    thread = await _thread("both")
    owner = SimpleNamespace(user=thread.options["get_user"](None))
    await DefaultRunStore().claim("t1", "live", request=owner, lease=RUN_LEASE)

    response = await thread.answered("second", *_POSTED, answers=[_APPROVED])

    assert (response.status_code, json.loads(response.content)["run_id"]) == (409, "live")
    assert thread.ran == []


class _OvertakenStore(DefaultRunStore):
    """A run store on which another run answers the park between a request's check and claim."""

    async def claim(self, thread_id: str, run_id: str, **options: Any) -> Any:
        if run_id == "second":
            request = options["request"]
            await super().claim(thread_id, "faster", request=request, lease=RUN_LEASE)
            await self.finish(thread_id, "faster", RunOutcome.COMPLETED, request=request)
        return await super().claim(thread_id, run_id, **options)


async def test_an_approval_another_one_overtook_does_not_run_the_call() -> None:
    thread = await _thread("both", run_store=_OvertakenStore())

    response = await thread.answered("second", *_POSTED, answers=[_APPROVED])

    assert (response.status_code, thread.ran) == (404, [])


async def test_two_approvals_sent_at_once_run_the_call_once_with_a_run_store() -> None:
    thread = await _thread("both")

    async def approve(run_id: str) -> int:
        response = await thread.answered(run_id, *_POSTED, answers=[_APPROVED])
        if response.status_code == 200:
            await _drain(response)
        return response.status_code

    codes = await asyncio.gather(approve("second"), approve("third"))

    assert thread.ran == ["old"]
    assert sorted(codes)[0] == 200
    assert sorted(codes)[1] in {404, 409}


async def test_a_park_kept_before_the_mount_had_a_step_store_is_proven_by_its_log() -> None:
    thread = await _thread("runs")
    thread.view = DjangoAGUIView(_registry(), **{**thread.options, "step_store": DefaultStepStore})

    await _refused(thread, _POSTED[0], _asks("c-purge", "purge", {"target": "all"}))
    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


async def test_a_park_whose_log_was_pruned_is_proven_by_its_snapshot() -> None:
    thread = await _thread("both")
    await StoredRunLog.objects.all().adelete()

    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]


async def test_a_thread_that_is_not_parked_holds_no_call() -> None:
    thread = await _thread("both")
    request = SimpleNamespace(user=thread.options["get_user"](None))
    runs, steps = DefaultRunStore(), DefaultStepStore(request)
    parked = await runs.get("t1", request=request)
    assert parked is not None

    held = await parked_approvals(runs, steps, parked, request=request)
    ended = replace(parked, status=ThreadRunStatus.FAILED)

    assert [call.tool_call_id for call in held] == ["c-purge"]
    assert await parked_approvals(runs, steps, ended, request=request) == []


@pytest.mark.parametrize(("mount", "runs"), [("steps", False), ("both", True)])
async def test_a_snapshot_with_no_waiting_mark_proves_a_call_only_beside_a_park(
    mount: str, runs: bool
) -> None:
    thread = await _thread(mount)
    async for snapshot in StoredSnapshot.objects.all():
        for message in snapshot.messages:
            message["metadata"] = None
        await snapshot.asave()

    if runs:
        await thread.post("second", *_POSTED, answers=[_APPROVED])
        assert thread.ran == ["old"]
    else:
        await _refused(thread, *_POSTED)


@pytest.mark.parametrize("held", [True, False], ids=["held", "not-held"])
async def test_an_anonymous_approval_is_checked_where_the_step_store_records_it(held: bool) -> None:
    keeper = SimpleNamespace(user=await _user_named("keeper"))
    options: dict[str, Any] = {
        "run_store": DefaultRunStore(),
        "get_user": lambda _request: AnonymousUser(),
        "require_authenticated": False,
        "step_store": lambda _request: DefaultStepStore(keeper),
    }
    thread = _Purges(None, **options)
    thread.script = [[_PURGE]]
    if held:
        await thread.post("first", _POSTED[0])
        await thread.post("second", *_POSTED, answers=[_APPROVED])
        assert thread.ran == ["old"]
    await _refused(thread, *_POSTED)
    await _refused(thread, *_POSTED)


@pytest.mark.parametrize("saves", [False, True], ids=["unsaved", "saved"])
async def test_a_visitor_with_no_session_yet_can_approve_the_first_held_call(saves: bool) -> None:
    conversations = DefaultConversationStore(allow_anonymous=True) if saves else None
    options: dict[str, Any] = {
        "get_user": None,
        "require_authenticated": False,
        "step_store": lambda request: DefaultStepStore(request, allow_anonymous=True),
        "conversation_store": conversations,
    }
    thread = _Purges(None, **options)
    thread.script = [[_PURGE]]
    sessions = "django.contrib.sessions"

    async def post(run_id: str, *messages: Any, answers: Any = ()) -> int:
        body = json.loads(_body(list(messages), run_id=run_id))
        response = await browser.post(
            "/agent/", {**body, "resume": list(answers)}, content_type="application/json"
        )
        if response.streaming:
            await _drain(response)
        return response.status_code

    with override_settings(
        ROOT_URLCONF=(path("agent/", thread.view),),
        MIDDLEWARE=[f"{sessions}.middleware.SessionMiddleware"],
        SESSION_ENGINE=f"{sessions}.backends.cache",
    ):
        browser = AsyncClient()
        held = await post("first", _POSTED[0])
        approved = await post("second", *_POSTED, answers=[_APPROVED])
        again = await post("third", *_POSTED, answers=[_APPROVED])

    assert (held, approved, again, thread.ran) == (200, 200, 404, ["old"])


async def test_a_refused_anonymous_approval_leaves_the_run_whose_id_it_reuses() -> None:
    keeper = SimpleNamespace(user=await _user_named("keeper"))
    options: dict[str, Any] = {
        "get_user": lambda _request: AnonymousUser(),
        "require_authenticated": False,
        "step_store": lambda _request: DefaultStepStore(keeper),
    }
    thread = _Purges(None, **options)
    thread.script = [[_PURGE]]
    await thread.post("first", _POSTED[0])

    refused = await thread.answered("first", *_POSTED, answers=[_APPROVED], thread_id="t2")

    kept = await DefaultStepStore(keeper).get_run(run_id="first")
    assert kept is not None
    assert (refused.status_code, thread.ran, kept.conversation_id) == (404, [], "t1")


async def test_an_anonymous_approval_goes_on_where_the_step_store_keeps_no_run() -> None:
    options = {"get_user": lambda _request: AnonymousUser(), "require_authenticated": False}
    thread = _Purges(None, **options)
    thread.script = [[_PURGE]]
    await thread.post("first", _POSTED[0])

    await thread.post("second", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old"]
    assert not await StoredRun.objects.aexists()


@pytest.mark.parametrize(
    ("signed_in", "stores"),
    [
        (True, {"conversation_store": None}),
        (True, {}),
        (False, {"run_store": DefaultRunStore(allow_anonymous=True)}),
    ],
    ids=["no-store", "conversations-only", "anonymous-run-store"],
)
async def test_an_approval_is_taken_as_posted_where_no_store_records_the_caller(
    signed_in: bool, stores: dict[str, Any]
) -> None:
    user = await _user_named("approver") if signed_in else AnonymousUser()
    options = {"step_store": None, "require_authenticated": signed_in, **stores}
    thread = _Purges(user, **options)
    thread.script = [[_PURGE]]
    await thread.post("first", _POSTED[0])

    await thread.post("second", *_POSTED, answers=[_APPROVED])
    await thread.post("third", *_POSTED, answers=[_APPROVED])

    assert thread.ran == ["old", "old"]


async def test_a_parked_thread_keeps_its_park_when_an_approval_is_refused() -> None:
    thread = await _thread("both")
    owner = SimpleNamespace(user=thread.options["get_user"](None))

    await _refused(thread, _POSTED[0], _asks("c-purge", "purge", {"target": "all"}))

    state = await DefaultRunStore().get("t1", request=owner)
    assert state is not None
    assert (state.status, state.last_run_id) == (ThreadRunStatus.WAITING, "first")


async def test_a_posted_request_with_no_approval_reads_no_record() -> None:
    thread = await _thread("steps")
    reads: list[str] = []

    class _Steps(DefaultStepStore):
        async def list_runs(self, **options: Any) -> Any:
            reads.append("list")
            return await super().list_runs(**options)

        async def get_run(self, **options: Any) -> Any:
            reads.append("get")
            return await super().get_run(**options)

    thread.view = DjangoAGUIView(_registry(), **{**thread.options, "step_store": _Steps})
    response = await thread.answered("second", _POSTED[0], _user("u2", "and"))
    assert reads == []
    await _drain(response)
    assert "list" not in reads


@pytest.mark.parametrize(
    ("mount", "status", "runs"), [("steps", 404, 1), ("runs", 404, 1), ("both", 200, 2)]
)
async def test_a_tool_that_asks_again_once_approved_needs_both_stores(
    mount: str, status: int, runs: int
) -> None:
    approved: list[bool] = []

    def confirm(ctx: RunContext[Any]) -> str:
        if ctx.tool_call_approved:
            approved.append(True)
        if len(approved) < 2:
            raise ApprovalRequired
        return "done"

    thread = await _thread(mount, ("confirm", {}, "c-1"), toolsets=[FunctionToolset([confirm])])
    posted = [_user("u1", "purge it"), _asks("c-1", "confirm", {})]
    answer = [_answer("c-1", approved=True)]
    frames = await thread.post("second", *posted, answers=answer)
    assert frames[-1]["outcome"]["type"] == "interrupt"

    response = await thread.answered("third", *posted, answers=answer)
    if status == 200:
        await _drain(response)

    assert (response.status_code, len(approved)) == (status, runs)


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_an_approval_is_compared_with_the_thread_the_run_reads(mount: str) -> None:
    thread = await _thread(mount)
    other = {**_asks("c-purge", "purge", {"target": "logs"}), "id": "inner"}
    note = {"id": "d", "role": "activity", "activityType": ENQUEUED_MESSAGES_ACTIVITY_TYPE}
    thread.store.rows["t1"] = replace(
        thread.store.rows["t1"], messages=[*thread.row, {**note, "content": {"messages": [other]}}]
    )
    file = {
        "id": "f",
        "role": "activity",
        "activityType": "pydantic_ai_file",
        "content": {"url": "data:text/plain;base64,aGk=", "media_type": "text/plain"},
    }

    await _refused(thread, *_POSTED, {**note, "content": {"messages": [file]}})
