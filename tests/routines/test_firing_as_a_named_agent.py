from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import NotPermitted, adispatch
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.routines.run_agent_spec import run_agent_spec

from django_ag_ui import WorkItemThreadError
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from tests.agent.team_mount import TeamMount
from tests.agentapp.models import TeamAgent, TeamWork, UnruledAgent
from tests.agentapp.team import named_agent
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
