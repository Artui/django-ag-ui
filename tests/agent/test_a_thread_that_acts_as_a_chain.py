from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import adispatch
from django_spec_agents import memory_namespace_for_agent, memory_namespace_for_run
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_memory_store import DefaultMemoryStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.memory_namespace_for_user import memory_namespace_for_user
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.run_work_item import run_work_item
from pydantic_ai_harness.memory import Memory

from django_ag_ui import ToolRegistry, WorkItemThreadError, tool
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.team_mount import TeamMount
from tests.agentapp.models import TeamAgent, TeamWork
from tests.agentapp.team import named_agent, person
from tests.stored_messages import without_saved_run

pytestmark = pytest.mark.django_db(transaction=True)

_PARENT = ThreadRef("t-parent", "helper")


class _Enqueued:
    """A work queue that only keeps what it is given; ``work`` runs it as a worker would."""

    def __init__(self) -> None:
        self.params: list[Any] = []

    def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
        self.params.append((params, actor))
        return uuid.uuid4().hex

    def state(self, run_id: str) -> None:
        return None


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> _Enqueued:
    queue = _Enqueued()
    monkeypatch.setattr(TeamWork, "queue", WorkQueue(queue, "work"))
    return queue


@pytest.fixture
def ana() -> Any:
    user = person("ana")
    named_agent("triage", user)
    return user


async def _work(mount: TeamMount, queued: _Enqueued) -> Any:
    spec = run_work_item(TeamWork, AGUIHeadlessRunner(mount.server), timeout=5, queue=mount.queue)
    params, actor = queued.params[-1]
    return await adispatch(spec, principal=actor, arguments=params)


@pytest.mark.parametrize("parent", [None, _PARENT], ids=["alone", "with a parent"])
async def test_the_first_run_and_every_later_one_act_as_the_chain(
    parent: ThreadRef | None, ana: Any, queued: _Enqueued
) -> None:
    mount = TeamMount()
    chain = (("agent", "triage"), ("user", str(ana.pk)))
    item = await sync_to_async(enqueue_work)(
        TeamWork, "triage", "sort it", [("user", ana.pk)], parent=parent
    )

    stop = await _work(mount, queued)
    turn = await mount.turn(ana, item.thread_id)
    later = await AGUIHeadlessRunner(mount.server).run_to_first_stop(
        "helper", "and again", ana, timeout=5, thread_id=item.thread_id
    )

    assert stop.value.outcome == later.outcome == RunOutcome.COMPLETED
    assert "RUN_FINISHED" in turn
    assert mount.acted_as == [chain] * 3
    assert [str(deps.principal) for deps in mount.ran] == [str(mount.ran[0].principal)] * 3
    assert [deps.user for deps in mount.ran] == [ana] * 3


@pytest.mark.parametrize("parent", [None, _PARENT], ids=["alone", "with a parent"])
async def test_a_browser_turn_first_acts_as_the_stored_chain(
    parent: ThreadRef | None, ana: Any
) -> None:
    mount = TeamMount()
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk), parent=parent)

    assert "RUN_FINISHED" in await mount.turn(ana, "t1")

    assert mount.acted_as == [(("agent", "triage"), ("user", str(ana.pk)))]


async def test_a_standing_duty_runs_with_its_charter_and_no_user(
    ana: Any, queued: _Enqueued
) -> None:
    await TeamAgent.objects.filter(handle="triage").aupdate(charter_tools=["lookup"])
    mount = TeamMount()
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [])

    await _work(mount, queued)
    turn = await mount.turn(ana, item.thread_id)

    assert "RUN_FINISHED" in turn
    assert mount.acted_as == [(("agent", "triage"),)] * 2
    assert [deps.user for deps in mount.ran] == [None, None]
    assert [deps.charter.tools for deps in mount.ran] == [mount.ran[0].charter.tools] * 2
    assert "lookup" in mount.ran[0].charter.tools


async def test_a_run_reads_the_agents_memory_and_never_the_persons(
    ana: Any, queued: _Enqueued
) -> None:
    store = DefaultMemoryStore()
    asked: list[str] = []

    def namespace(ctx: Any) -> str:
        asked.append(memory_namespace_for_run(ctx.deps))
        return asked[-1]

    mount = TeamMount(capabilities=[Memory(store, namespace=namespace)])
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])

    await _work(mount, queued)
    await mount.turn(ana, item.thread_id)
    assert set(asked) == {memory_namespace_for_agent("triage")}

    asked.clear()
    await mount.turn(ana, "t-own", run_id="r2")
    assert set(asked) == {memory_namespace_for_user(ana)}


class _Audit:
    """Keeps the error of every record."""

    def __init__(self) -> None:
        self.errors: list[str | None] = []

    def record(self, event: Any) -> None:
        self.errors.append(event.error)


async def test_an_agent_disabled_since_is_refused_and_its_parent_told(ana: Any) -> None:
    audit = _Audit()
    mount = TeamMount(audit_logger=audit)
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk), parent=_PARENT)
    await TeamAgent.objects.filter(handle="triage").aupdate(enabled=False)

    turn = await mount.turn(ana, "t1")

    assert "RUN_STARTED" in turn and "RUN_ERROR" in turn and "RUN_FINISHED" not in turn
    assert mount.offered == [] == mount.ran
    request = mount.server.headless_request(ana)
    state = await DefaultRunStore().get("t1", request=request)
    assert state is not None and state.active_run_id is None
    told = await mount.queue.pending(_PARENT, request=request)
    assert [message.kind for message in told] == [InboundKind.REPORT]
    kept = await DefaultConversationStore().load("t1", request=request)
    assert kept is not None and kept.lineage is not None
    assert [message["content"] for message in without_saved_run(kept.messages)] == ["go on"]
    assert len(audit.errors) == 1


async def test_a_chain_stored_between_the_check_and_the_claim_stops_the_run(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount = TeamMount()
    claim = DefaultRunStore.claim

    async def claiming(store: Any, *args: Any, **kwargs: Any) -> Any:
        await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))
        return await claim(store, *args, **kwargs)

    monkeypatch.setattr(DefaultRunStore, "claim", claiming)

    assert "RUN_ERROR" in await mount.turn(ana, "t1")
    assert mount.offered == []


def _delete_as_it_is_claimed(monkeypatch: pytest.MonkeyPatch, thread_id: str) -> None:
    claim = DefaultRunStore.claim

    async def claiming(store: Any, *args: Any, **kwargs: Any) -> Any:
        await DefaultConversationStore().delete(thread_id, request=kwargs["request"])
        return await claim(store, *args, **kwargs)

    monkeypatch.setattr(DefaultRunStore, "claim", claiming)


@pytest.mark.parametrize("browser", [False, True], ids=["headless", "browser"])
async def test_a_thread_deleted_between_the_check_and_the_claim_never_runs_as_the_person(
    browser: bool, ana: Any, queued: _Enqueued, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit = _Audit()
    mount = TeamMount(audit_logger=audit)
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])
    await _work(mount, queued)
    _delete_as_it_is_claimed(monkeypatch, item.thread_id)

    if browser:
        assert "RUN_ERROR" in await mount.turn(ana, item.thread_id)
    else:
        later = await AGUIHeadlessRunner(mount.server).run_to_first_stop(
            "helper", "and again", ana, timeout=5, thread_id=item.thread_id
        )
        assert later.outcome == RunOutcome.ERROR

    assert len(mount.ran) == 1
    request = mount.server.headless_request(ana)
    assert await DefaultConversationStore().load(item.thread_id, request=request) is None
    assert [str(error).startswith("run failed: ") for error in audit.errors] == [True]


async def test_a_chains_thread_that_is_no_work_items_is_not_saved_again_either(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount = TeamMount()
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))
    _delete_as_it_is_claimed(monkeypatch, "t1")

    assert "RUN_ERROR" in await mount.turn(ana, "t1")

    assert mount.ran == []
    request = mount.server.headless_request(ana)
    assert await DefaultConversationStore().load("t1", request=request) is None


async def test_a_fork_of_a_work_items_thread_runs_as_the_person_alone(
    ana: Any, queued: _Enqueued
) -> None:
    mount = TeamMount()
    await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])
    stop = await _work(mount, queued)

    forked = await mount.turn(ana, "t-fork", run_id="r-fork", fork=stop.value.run_id)

    assert "RUN_FINISHED" in forked
    assert mount.ran[-1].chain == ()
    assert mount.ran[-1].user == ana


async def test_another_person_is_told_only_that_the_thread_cannot_be_run(
    ana: Any, queued: _Enqueued
) -> None:
    mount = TeamMount()
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])
    await _work(mount, queued)

    refused = await mount.turn(await sync_to_async(person)("bo"), item.thread_id)

    assert refused.status_code == 409
    body = {"error": "that thread cannot be run", "thread_id": item.thread_id}
    assert json.loads(refused.content) == body
    assert len(mount.ran) == 1


class _Asked:
    """A router that decides nothing and notes the models it is asked to read."""

    def __init__(self) -> None:
        self.read: list[Any] = []

    def db_for_read(self, model: Any, **hints: Any) -> None:
        self.read.append(model)


async def test_whether_a_thread_is_a_work_items_is_asked_of_the_write_alias(
    ana: Any, queued: _Enqueued, settings: Any
) -> None:
    mount = TeamMount()
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])
    asked = _Asked()
    settings.DATABASE_ROUTERS = [asked]

    refused = await mount.turn(ana, item.thread_id)

    assert refused.status_code == 409
    assert TeamWork not in asked.read


async def test_a_lookups_own_timeout_error_is_an_error_and_not_the_run_timing_out(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount = TeamMount(config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=30))
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))

    def unreachable() -> Any:
        raise TimeoutError("the directory did not answer")

    monkeypatch.setattr(TeamWork, "principal_resolvers", unreachable)

    turn = await mount.turn(ana, "t1")

    events = [json.loads(line[6:]) for line in turn.splitlines() if line.startswith("data: ")]
    assert [event["code"] for event in events if event["type"] == "RUN_ERROR"] == ["error"]
    state = await DefaultRunStore().get("t1", request=mount.server.headless_request(ana))
    assert state is not None and state.reason is RunEndReason.ERROR
    assert mount.ran == []


async def test_a_mount_with_no_work_items_refuses_the_thread(ana: Any) -> None:
    mount = TeamMount(work_items=None)
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))

    with pytest.raises(ImproperlyConfigured, match="work_items="):
        await mount.turn(ana, "t1")
    lineage = ChildLineageRecord(_PARENT, 1, None, chain=[["agent", "triage"]])
    with pytest.raises(ImproperlyConfigured, match="work_items="):
        await AGUIHeadlessRunner(mount.server).start(
            "helper", "go", ana, timeout=5, thread_id="t2", lineage=lineage
        )

    assert mount.ran == []
    assert await DefaultRunStore().get("t2", request=mount.server.headless_request(ana)) is None


def test_work_items_need_an_inbound_queue() -> None:
    with pytest.raises(ImproperlyConfigured, match="inbound_queue="):
        TeamMount(inbound_queue=None)


async def test_a_start_that_names_only_its_routine_keeps_the_stored_bounds(ana: Any) -> None:
    registry = ToolRegistry()

    @tool(registry)
    def lookup() -> str:
        """Look it up."""
        return "found"

    @tool(registry)
    def wider() -> str:
        """A tool the parent never had."""
        return "found"

    mount = TeamMount(registry=registry)
    lineage = ChildLineageRecord(_PARENT, 1, ["lookup"])
    kept = Conversation("t1", owner_id=str(ana.pk), parent=_PARENT, lineage=lineage)
    await DefaultConversationStore().save(kept, request=mount.server.headless_request(ana))

    await AGUIHeadlessRunner(mount.server).run_to_first_stop(
        "helper", "go", ana, timeout=5, thread_id="t1", routine_id="7"
    )

    assert mount.offered == [["lookup"]]


async def test_a_start_that_names_only_its_lineage_hands_the_store_the_stored_routine(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount = TeamMount()
    request = mount.server.headless_request(ana)
    lineage = ChildLineageRecord(_PARENT, 1, None)
    kept = Conversation("t1", owner_id=str(ana.pk), parent=_PARENT, routine_id="7")
    await DefaultConversationStore().save(kept, request=request)
    saved: list[Conversation] = []
    save = DefaultConversationStore.save

    async def saving(store: Any, conversation: Conversation, **kwargs: Any) -> Any:
        saved.append(conversation)
        return await save(store, conversation, **kwargs)

    monkeypatch.setattr(DefaultConversationStore, "save", saving)

    await AGUIHeadlessRunner(mount.server).run_to_first_stop(
        "helper", "go", ana, timeout=5, thread_id="t1", lineage=lineage
    )

    assert (saved[0].routine_id, saved[0].parent, saved[0].lineage) == ("7", _PARENT, lineage)


@pytest.mark.parametrize("stored", [False, True], ids=["never stored", "stored without a lineage"])
async def test_a_work_items_thread_with_no_lineage_is_refused(
    stored: bool, ana: Any, queued: _Enqueued
) -> None:
    mount = TeamMount()
    item = await sync_to_async(enqueue_work)(TeamWork, "triage", "sort it", [("user", ana.pk)])
    request = mount.server.headless_request(ana)
    if stored:
        bare = Conversation(item.thread_id, owner_id=str(ana.pk))
        await DefaultConversationStore().save(bare, request=request)

    turn = await mount.turn(ana, item.thread_id)
    with pytest.raises(WorkItemThreadError, match=item.thread_id):
        await AGUIHeadlessRunner(mount.server).start(
            "helper", "go", ana, timeout=5, thread_id=item.thread_id
        )
    with pytest.raises(WorkItemThreadError, match=item.thread_id):
        await AGUIHeadlessRunner(mount.server, queue=queued).start(
            "helper", "go", ana, timeout=5, thread_id=item.thread_id
        )

    assert turn.status_code == 409
    assert mount.ran == []
    assert await DefaultRunStore().get(item.thread_id, request=request) is None
    kept = await DefaultConversationStore().load(item.thread_id, request=request)
    assert (kept is not None) is stored
