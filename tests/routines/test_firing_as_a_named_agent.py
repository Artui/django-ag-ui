from __future__ import annotations

import json
from contextlib import nullcontext
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory
from django_service_specs import NotPermitted, adispatch
from django_spec_agents import NullConversationStore, ToolGuardConfig
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from pydantic_ai import RunContext
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui import ToolRegistry, WorkItemThreadError, tool
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.team_mount import TeamMount
from tests.agent.worker_queue import WorkerQueue
from tests.agentapp.models import TeamAgent, TeamWork, UnruledAgent
from tests.agentapp.team import named_agent
from tests.queued_by_an_older_release import queued_by_an_older_release
from tests.routineapp.models import ShiftRoutine, TeamRoutine
from tests.routineapp.people import duty, person, routine

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def ann() -> Any:
    """Sponsors the agent ``triage``."""
    ann = person("ann")
    named_agent("triage", ann, charter_tools=["look"])
    return ann


async def _fire(mount: TeamMount, row: TeamRoutine, user: Any) -> Any:
    spec = run_agent_spec(TeamRoutine, AGUIHeadlessRunner(mount.server), timeout=5)
    await TeamRoutine.objects.filter(pk=row.pk).aupdate(last_thread_id="t1")
    firing = {"routine_id": row.pk, "thread_id": "t1"}
    return (await adispatch(spec, principal=user, arguments=firing)).value


@pytest.mark.parametrize("work_items", [None, TeamWork], ids=["routines only", "work items too"])
async def test_a_firing_and_a_later_turn_in_its_thread_act_as_the_agent_and_the_requester(
    work_items: Any, ann: Any
) -> None:
    mount = TeamMount(work_items=work_items, routine_model=TeamRoutine, routine_authoring=True)
    bob = await sync_to_async(person)("bob")
    row = await sync_to_async(routine)(bob, actor="triage")

    stop = await _fire(mount, row, bob)
    turn = await mount.turn(bob, "t1")

    assert stop.outcome == RunOutcome.COMPLETED
    assert "RUN_FINISHED" in turn
    assert mount.acted_as == [(("agent", "triage"), ("user", str(bob.pk)))] * 2
    assert [deps.user for deps in mount.ran] == [bob] * 2
    assert mount.offered == [[], []]


async def test_a_mount_with_work_items_looks_a_routines_chain_up_with_their_resolvers(
    ann: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[None] = []
    resolvers = TeamWork.principal_resolvers

    def own(cls: Any) -> Any:
        asked.append(None)
        return resolvers()

    monkeypatch.setattr(TeamWork, "principal_resolvers", classmethod(own))
    row = await sync_to_async(duty)("triage")
    await _fire(TeamMount(routine_model=TeamRoutine), row, ann)
    assert asked == [None]


async def test_a_standing_duty_acts_as_the_agent_alone(ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(duty)("triage")

    stop = await _fire(mount, row, ann)
    turn = await mount.turn(ann, "t1")

    assert stop.outcome == RunOutcome.COMPLETED
    assert "RUN_FINISHED" in turn
    assert mount.acted_as == [(("agent", "triage"),)] * 2
    assert [deps.user for deps in mount.ran] == [None] * 2


async def test_a_routine_with_no_actor_still_runs_as_its_requester_alone(ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(routine)(ann)

    assert (await _fire(mount, row, ann)).outcome == RunOutcome.COMPLETED

    assert mount.acted_as == [()]
    assert mount.ran[0].user == ann


async def test_an_agent_disabled_since_runs_nothing(ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(duty)("triage")
    await _fire(mount, row, ann)
    await TeamAgent.objects.filter(handle="triage").aupdate(enabled=False)

    assert "RUN_ERROR" in await mount.turn(ann, "t1")
    with pytest.raises(NotPermitted):
        await _fire(mount, row, ann)
    assert len(mount.ran) == 1


async def _forget(mount: TeamMount, user: Any) -> None:
    request = mount.server.headless_request(user)
    await mount.server.delete_conversation("t1", request=request)


async def _purge() -> None:
    """Delete the thread's row as a host's own cleanup does, which ends no wait."""
    await StoredConversation.objects.filter(thread_id="t1").adelete()


@pytest.mark.parametrize(
    "make",
    [duty, lambda handle: routine(person("bob"), actor=handle)],
    ids=["duty", "with a requester"],
)
async def test_a_firings_deleted_thread_is_not_run_as_the_person(make: Any, ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(make)("triage")
    owner = await sync_to_async(row.thread_owner)()
    await _fire(mount, row, owner)
    await _forget(mount, owner)

    turn = await mount.turn(owner, "t1")
    assert len(mount.ran) == 1
    assert turn.status_code == 409
    with pytest.raises(WorkItemThreadError, match="a routine with an actor"):
        await AGUIHeadlessRunner(mount.server).start(
            "helper", "go", owner, timeout=5, thread_id="t1"
        )
    assert "RUN_FINISHED" in await mount.turn(owner, "c1")
    assert len(mount.ran) == 2


async def _model_that_wipes(messages: list[Any], info: Any) -> Any:
    if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
        yield "done"
    else:
        yield {0: DeltaToolCall(name="wipe", json_args="{}", tool_call_id="c1")}


def _wiping_mount(did: list[Any], **options: Any) -> TeamMount:
    registry = ToolRegistry()

    @tool(registry, destructive=True)
    def wipe(ctx: RunContext[Any]) -> str:
        """Wipe."""
        did.append(ctx.deps.chain)
        return "ok"

    guard = ToolGuardConfig(enabled=True)
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=5, tool_guard=guard)
    model = FunctionModel(stream_function=_model_that_wipes)
    options = {"work_items": None, "routine_model": TeamRoutine, "model": model, **options}
    return TeamMount(registry=registry, config=config, **options)


_EMPTY_BODY: dict[str, Any] = {"state": {}, "tools": [], "context": [], "forwardedProps": {}}


async def _approve(
    mount: TeamMount,
    user: Any,
    thread_id: str,
    run_id: str,
    route: str = "resume",
    detach: bool = False,
) -> Any:
    """Approve the parked call through ``route``; the main one is posted the call it answers."""
    view = next(p for p in mount.server.urls[0] if p.name == route).callback
    at = {"resume_from": run_id} if route == "resume" else {}
    call = {"id": "c1", "type": "function", "function": {"name": "wipe", "arguments": "{}"}}
    said = [
        {"id": "u1", "role": "user", "content": "go on"},
        {"id": "a1", "role": "assistant", "toolCalls": [call]},
    ]
    messages = [] if at else said
    answer = {"interruptId": "int-c1", "status": "resolved", "payload": {"approved": True}}
    body = {"threadId": thread_id, "messages": messages, "resume": [answer], **_EMPTY_BODY}
    body |= {"runId": f"answer-{route}", "forwardedProps": {"detach": detach}}
    request = RequestFactory().post("/", json.dumps(body), content_type="application/json")
    request.user = user
    response = await view(request, **at)
    if response.streaming:
        [chunk async for chunk in response.streaming_content]
    return response.status_code


@pytest.mark.parametrize(("thread", "expected"), [("kept", 200), ("deleted", 404), ("purged", 409)])
@pytest.mark.parametrize("routine_kept", [True, False], ids=["", "routine deleted"])
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_an_earlier_firings_parked_call_never_runs_as_the_person(
    route: str, routine_kept: bool, thread: str, expected: int
) -> None:
    did: list[Any] = []
    mount = _wiping_mount(did)
    ann = await sync_to_async(person)("ann")
    await sync_to_async(named_agent)("triage", ann, charter_tools=["wipe"])
    row = await sync_to_async(duty)("triage")
    parked = await _fire(mount, row, ann)
    await TeamRoutine.objects.filter(pk=row.pk).aupdate(last_thread_id="t2")
    if not routine_kept:
        await TeamRoutine.objects.filter(pk=row.pk).adelete()
    if thread == "deleted":
        await _forget(mount, ann)
    if thread == "purged":
        await _purge()

    status = await _approve(mount, ann, "t1", parked.run_id, route)

    assert did == ([(("agent", "triage"),)] if thread == "kept" else [])
    assert status == expected


@pytest.mark.parametrize(
    "options",
    [{}, {"conversation_store": NullConversationStore(), "inbound_queue": None}],
    ids=["stored", "no conversations"],
)
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_a_persons_own_parked_call_is_still_theirs_to_approve(
    route: str, options: Any
) -> None:
    did: list[Any] = []
    mount = _wiping_mount(did, **options)
    ann = await sync_to_async(person)("ann")
    await mount.turn(ann, "c1")
    assert await _approve(mount, ann, "c1", "r1", route) == 200
    assert did == [()]


@pytest.mark.parametrize(
    ("known", "status", "ran"),
    [(AnonymousUser, 200, [()]), (lambda: person("ann"), 404, [])],
    ids=["anonymous", "ann"],
)
async def test_an_answer_on_a_thread_the_server_never_kept_runs_only_where_it_keeps_no_record(
    known: Any, status: int, ran: list[Any]
) -> None:
    did: list[Any] = []
    mount = _wiping_mount(did, require_authenticated=False)
    user = await sync_to_async(known)()
    assert await _approve(mount, user, "c1", "r1", "endpoint") == status
    assert did == ran


def _queued_mount(did: list[Any], **options: Any) -> tuple[TeamMount, WorkerQueue]:
    class _Late:
        def enqueue(self, *args: Any, **options: Any) -> str:
            return queue.enqueue(*args, **options)

    mount = _wiping_mount(did, firing_queue=_Late(), **options)
    queue = WorkerQueue(AGUIHeadlessRunner(mount.server))
    return mount, queue


async def test_a_queued_answer_that_names_an_earlier_run_is_refused() -> None:
    async def model(messages: list[Any], info: Any) -> Any:
        if len(messages) == 1:
            yield "hello"
        else:
            yield {0: DeltaToolCall(name="wipe", json_args="{}", tool_call_id="c1")}

    did: list[Any] = []
    mount, queue = _queued_mount(did, model=FunctionModel(stream_function=model))
    ann = await sync_to_async(person)("ann")
    await mount.turn(ann, "c1")
    said = [{"id": f"u{i}", "role": "user", "content": "go on"} for i in (1, 2)]
    said.insert(1, {"id": "a1", "role": "assistant", "content": "hello"})
    await mount.turn(ann, "c1", *said, run_id="r2")

    assert await _approve(mount, ann, "c1", "r1", detach=True) == 404
    assert queue.enqueued == []


@pytest.mark.parametrize("older", [False, True], ids=["", "older release"])
@pytest.mark.parametrize("kept", [True, False], ids=["kept", "deleted"])
@pytest.mark.parametrize("route", ["resume", "endpoint"])
async def test_a_queued_answer_is_refused_when_its_thread_went_as_it_waited_for_a_worker(
    route: str, kept: bool, older: bool
) -> None:
    did: list[Any] = []
    mount, queue = _queued_mount(did)
    ann = await sync_to_async(person)("ann")
    await sync_to_async(named_agent)("triage", ann, charter_tools=["wipe"])
    parked = await _fire(mount, await sync_to_async(duty)("triage"), ann)
    await TeamRoutine.objects.aupdate(last_thread_id="t2")
    assert await _approve(mount, ann, "t1", parked.run_id, route, detach=True) == 200
    assert (len(queue.enqueued), did) == (1, [])
    if not kept:
        await _forget(mount, ann)

    if older:
        await queued_by_an_older_release()
    raises = older and not kept
    with pytest.raises(LookupError, match="resumes") if raises else nullcontext():
        await queue.work()
    assert did == ([(("agent", "triage"),)] if kept else [])


async def test_only_an_answer_to_a_call_still_parked_is_refused_on_a_deleted_thread() -> None:
    did: list[Any] = []
    mount = _wiping_mount(did)
    ann = await sync_to_async(person)("ann")
    await mount.turn(ann, "t1")
    await _forget(mount, ann)
    assert "RUN_STARTED" in await mount.turn(ann, "t1", run_id="r2")

    assert await _approve(mount, ann, "t1", "r2") == 200
    await _forget(mount, ann)
    assert await _approve(mount, ann, "t1", "r2", "endpoint") == 404
    assert did == [()]


@pytest.mark.parametrize("route", ["resume", "endpoint"])
@pytest.mark.parametrize("options", [{}, {"inbound_queue": None}], ids=["queue", "no queue"])
async def test_a_deleted_threads_call_can_no_longer_be_approved(options: Any, route: str) -> None:
    did: list[Any] = []
    mount = _wiping_mount(did, routine_model=ShiftRoutine, **options)
    ann = await sync_to_async(person)("ann")
    await mount.turn(ann, "t1")
    await _forget(mount, ann)
    assert await _approve(mount, ann, "t1", "r1", route) == 404
    assert did == []


@pytest.mark.parametrize("route", ["resume", "endpoint"])
@pytest.mark.parametrize(
    ("options", "refused"),
    [({}, True), ({"inbound_queue": None}, False)],
    ids=["may be a child session's", "no inbound queue"],
)
async def test_a_purged_threads_call_is_refused_where_it_may_have_had_limits(
    options: Any, refused: bool, route: str
) -> None:
    did: list[Any] = []
    mount = _wiping_mount(did, routine_model=ShiftRoutine, **options)
    ann = await sync_to_async(person)("ann")
    await mount.turn(ann, "t1")
    await _purge()
    assert await _approve(mount, ann, "t1", "r1", route) == (409 if refused else 200)
    assert did == ([] if refused else [()])


async def test_a_thread_deleted_as_its_run_begins_is_not_run_as_the_person(ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(routine)(ann)
    await TeamRoutine.objects.filter(pk=row.pk).aupdate(actor="triage", last_thread_id="t1")
    act = mount.server._view._acting(mount.server.headless_request(ann), "t1", None)
    assert act is not None
    with pytest.raises(WorkItemThreadError):
        await act(None)  # ty: ignore[invalid-argument-type]


async def test_a_requesters_own_firing_stays_theirs_deleted_or_with_an_actor_since(
    ann: Any,
) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine)
    row = await sync_to_async(routine)(ann)
    await _fire(mount, row, ann)
    await TeamRoutine.objects.filter(pk=row.pk).aupdate(actor="triage")
    assert "RUN_FINISHED" in await mount.turn(ann, "t1", run_id="r2")

    await TeamRoutine.objects.filter(pk=row.pk).aupdate(actor="")
    await _forget(mount, ann)
    assert "RUN_FINISHED" in await mount.turn(ann, "t1", run_id="r3")
    assert mount.acted_as == [()] * 3


async def test_a_mount_with_no_inbound_queue_goes_on_with_an_ordinary_conversation(
    ann: Any,
) -> None:
    mount = TeamMount(work_items=None, routine_model=TeamRoutine, inbound_queue=None)
    assert "RUN_FINISHED" in await mount.turn(ann, "c1")
    assert "RUN_FINISHED" in await mount.turn(ann, "c1", run_id="r2")
    assert mount.acted_as == [()] * 2


async def test_a_routine_model_that_names_no_agents_cannot_run_a_chain(ann: Any) -> None:
    mount = TeamMount(work_items=None, routine_model=ShiftRoutine)
    await mount.keep(ann, "t1", ("agent", "triage"), ("user", ann.pk))
    with pytest.raises(ImproperlyConfigured, match="routine_model= with a named_agent_model"):
        await mount.turn(ann, "t1")


def test_a_mount_whose_routines_and_work_name_two_agent_models_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(TeamRoutine, "named_agent_model", classmethod(lambda cls: UnruledAgent))
    with pytest.raises(ImproperlyConfigured, match="two models in named_agent_model"):
        TeamMount(routine_model=TeamRoutine)
