from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.http import StreamingHttpResponse
from django.test import RequestFactory
from django_service_specs import SelectorKind, SelectorSpec, Unrestricted, adispatch
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredThreadRun
from django_spec_agents.guides import Guide
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import ROUTINE_AUTHORING_TOOLS, RoutineCard
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_mcp import MCPServer
from pydantic_ai import Agent
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui import ROUTINES_KEY, AGUIServer, publish_invalidation
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.resource_invalidation import INVALIDATE_EVENT_NAME
from django_ag_ui.answers import AnswersServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.worker_queue import WorkerQueue
from tests.routineapp.models import TeamRoutine
from tests.routineapp.people import WEEKDAYS_AT_8, person, routine

_ALL = sorted(ROUTINE_AUTHORING_TOOLS)
_PARENT = ThreadRef("t-parent", "planner")
_DRAFT = {
    "name": "morning triage",
    "prompt": "Triage the inbox.",
    "schedule": WEEKDAYS_AT_8,
    "timezone": "Europe/Paris",
}


class _Model:
    """Records the routine tools each request offers; makes ``calls`` in turn, ``None`` a reply."""

    def __init__(self, *calls: tuple[str, dict[str, Any]] | None) -> None:
        self.offered: list[list[str]] = []
        self.told: list[str] = []
        self._calls = list(calls)

    def build(self) -> FunctionModel:
        async def stream_fn(messages: list, info: AgentInfo) -> Any:
            names = {t.name for t in info.function_tools}
            self.offered.append(sorted(names & ROUTINE_AUTHORING_TOOLS))
            self.told.append(str(info.instructions))
            call = self._calls.pop(0) if self._calls else None
            if call is not None:
                name, args = call
                call_id = f"c{len(self.offered)}"
                yield {
                    0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)
                }
            else:
                yield "Done."

        return FunctionModel(stream_function=stream_fn)


def _server(model: _Model, registry: ToolRegistry | None = None, **overrides: Any) -> AGUIServer:
    options: dict[str, Any] = {
        "model": model.build(),
        "csrf_exempt": True,
        "conversation_store": DefaultConversationStore(),
        "step_store": DefaultStepStore,
        "run_store": DefaultRunStore(),
        "config": build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=30),
        "id": "helper",
        "inbound_queue": DefaultInboundQueue(),
        "routine_model": TeamRoutine,
        "routine_authoring": True,
        **overrides,
    }
    return AGUIServer(ToolRegistry() if registry is None else registry, **options)


def _route(server: AGUIServer, name: str) -> Any:
    return next(p.callback for p in server.urls[0] if p.name == name)


def _post(user: Any, run_id: str = "r1", **body: Any) -> Any:
    posted = {
        "threadId": "t1",
        "runId": run_id,
        "state": {},
        "messages": [{"id": f"u-{run_id}", "role": "user", "content": "Go."}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
        **body,
    }
    request = RequestFactory().post("/", data=json.dumps(posted), content_type="application/json")
    request.user = user
    return request


async def _events(response: Any) -> list[dict[str, Any]]:
    assert isinstance(response, StreamingHttpResponse)
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    lines = "".join(chunks).splitlines()
    return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


async def _turn(server: AGUIServer, user: Any, run_id: str = "r1", **body: Any) -> Any:
    return await _events(await _route(server, "endpoint")(_post(user, run_id, **body)))


async def _ann() -> Any:
    return await sync_to_async(person)("ann")


async def _child(user: Any, *, lineage: bool = True) -> None:
    """A child of a parent that had the routine tools, so the parent's bounds do not hide them."""
    record = ChildLineageRecord(root=_PARENT, depth=1, tools=_ALL, gated=[])
    child = Conversation(
        "t1",
        messages=[],
        owner_id=str(user.pk),
        parent=_PARENT,
        lineage=record if lineage else None,
    )
    request = RequestFactory().get("/")
    request.user = user
    await DefaultConversationStore().save(child, request=request)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("setting", "offered"), [({}, _ALL), ({"routine_authoring": False}, [])])
async def test_a_browser_run_is_offered_the_tools_only_with_the_setting(
    setting: dict[str, Any], offered: list[str]
) -> None:
    model = _Model()
    await _turn(_server(model, **setting), await _ann())
    assert model.offered == [offered]


@pytest.mark.django_db(transaction=True)
async def test_the_setting_is_off_by_default() -> None:
    model = _Model()
    server = AGUIServer(
        ToolRegistry(), model=model.build(), csrf_exempt=True, id="h", routine_model=TeamRoutine
    )
    await _turn(server, await _ann())
    assert model.offered == [[]]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize(
    "guard",
    [
        ToolGuardConfig(),
        ToolGuardConfig(enabled=True),
        ToolGuardConfig(enabled=True, exempt=frozenset({"create_routine"})),
    ],
    ids=["guard-off", "guard-on", "exempt"],
)
async def test_a_browser_run_creates_a_routine_once_the_person_approves(
    guard: ToolGuardConfig, approved: bool
) -> None:
    ann = await _ann()
    model = _Model(("create_routine", _DRAFT))
    config = build_ag_ui_config(heartbeat_seconds=0, tool_guard=guard)
    server = _server(model, config=config)

    asked = await _turn(server, ann)

    assert not await TeamRoutine.objects.aexists()
    [interrupt] = asked[-1]["outcome"]["interrupts"]
    assert "Create the routine 'morning triage', run as ann on the agent 'helper'?" in json.dumps(
        interrupt
    )

    answer = {
        "interruptId": interrupt["id"],
        "status": "resolved",
        "payload": {"approved": approved},
    }
    request = _post(ann, "r2", messages=[], resume=[answer])
    events = await _events(await _route(server, "resume")(request, resume_from="r1"))

    made = [(r.name, r.requester_id, r.agent_id) async for r in TeamRoutine.objects.all()]
    assert made == ([("morning triage", ann.pk, "helper")] if approved else [])
    announced = [e["value"] for e in events if e.get("name") == INVALIDATE_EVENT_NAME]
    pks = [r.pk async for r in TeamRoutine.objects.all()]
    keys = [{"keys": ["routines", f"routines/{pk}"], "reason": "routine_saved"} for pk in pks]
    assert announced == keys


@pytest.mark.django_db(transaction=True)
async def test_an_approval_posted_to_the_endpoint_with_its_history_creates_the_routine() -> None:
    ann = await _ann()
    server = _server(_Model(("create_routine", _DRAFT)))
    asked = await _turn(server, ann)
    [interrupt] = asked[-1]["outcome"]["interrupts"]
    function = {"name": "create_routine", "arguments": json.dumps(_DRAFT)}
    call = {"id": interrupt["toolCallId"], "type": "function", "function": function}
    history = [
        {"id": "u-r1", "role": "user", "content": "Go."},
        {"id": "a1", "role": "assistant", "toolCalls": [call]},
    ]
    answer = {
        "interruptId": interrupt["id"],
        "status": "resolved",
        "payload": {"approved": True},
    }

    await _turn(server, ann, "r2", messages=history, resume=[answer])

    made = await TeamRoutine.objects.aget()
    assert (made.name, made.requester_id, made.agent_id) == ("morning triage", ann.pk, "helper")


async def _written(name: str, ann: Any, **setting: Any) -> tuple[AGUIServer, dict[str, Any]]:
    """The server and the interrupt of the write ``name`` asks for, on ann's own routine."""
    made = await sync_to_async(routine)(ann)
    args = {
        "create_routine": _DRAFT,
        "update_routine": {**_DRAFT, "routine_id": str(made.pk)},
        "pause_routine": {"routine_id": str(made.pk)},
    }[name]
    server = _server(_Model((name, args)), **setting)
    [interrupt] = (await _turn(server, ann))[-1]["outcome"]["interrupts"]
    return server, interrupt


def _french(card: RoutineCard) -> str:
    """Queries, as a host's hook may, which only works off the event loop."""
    drafted = "" if card.draft is None else f" : {card.draft.name}"
    return f"{card.operation} pour {card.routine.requester}{drafted}, {TeamRoutine.objects.count()}"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("create_routine", "create pour ann : morning triage, 1"),
        ("update_routine", "update pour ann : morning triage, 1"),
        ("pause_routine", "pause pour ann, 1"),
    ],
)
async def test_a_hosts_function_words_the_card_of_each_write(name: str, text: str) -> None:
    _, interrupt = await _written(name, await _ann(), routine_card_text=_french)
    assert interrupt["metadata"]["x-confirm"] == text


_DEFAULT_DETAILS = (
    "run as ann on the agent 'helper'?\nPrompt: Triage the inbox.\n"
    "Schedule: every Mon, Tue, Wed, Thu, Fri at 08:00, Europe/Paris\n"
    "Pre-approved tools: none\nEnabled: yes"
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("create_routine", f"Create the routine 'morning triage', {_DEFAULT_DETAILS}"),
        ("update_routine", f"Update the routine 'standup' (id {{pk}}), {_DEFAULT_DETAILS}"),
        (
            "pause_routine",
            "Pause the routine 'standup' (id {pk}), which runs as ann on the agent 'helper'?",
        ),
    ],
)
async def test_without_a_card_function_each_card_has_the_default_text(name: str, text: str) -> None:
    _, interrupt = await _written(name, await _ann())
    pk = (await TeamRoutine.objects.aget()).pk
    assert interrupt["metadata"]["x-confirm"] == text.format(pk=pk)


@pytest.mark.django_db(transaction=True)
async def test_a_write_approved_on_a_worded_card_is_saved() -> None:
    ann = await _ann()
    server, interrupt = await _written("pause_routine", ann, routine_card_text=_french)
    answer = {"interruptId": interrupt["id"], "status": "resolved", "payload": {"approved": True}}
    request = _post(ann, "r2", messages=[], resume=[answer])
    await _events(await _route(server, "resume")(request, resume_from="r1"))
    assert not (await TeamRoutine.objects.aget()).enabled


@pytest.mark.django_db(transaction=True)
async def test_a_card_function_that_returns_no_text_asks_nobody_and_writes_nothing() -> None:
    server = _server(_Model(("create_routine", _DRAFT)), routine_card_text=lambda card: "")
    events = await _turn(server, await _ann())
    assert "interrupts" not in json.dumps(events)
    assert not await TeamRoutine.objects.aexists()


async def _listed(server: AGUIServer, user: Any) -> list[dict[str, Any]]:
    """The interrupts a reload shows for the one thread ``user`` has."""
    request = RequestFactory().get("/")
    request.user = user
    response = await _route(server, "threads")(request)
    [row] = json.loads(response.content)["threads"]
    return row["interrupts"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "setting", [{}, {"routine_card_text": _french}], ids=["default-text", "hosts-text"]
)
async def test_a_reloaded_thread_asks_with_the_text_the_card_had(setting: dict[str, Any]) -> None:
    ann = await _ann()
    server = _server(_Model(("create_routine", _DRAFT)), **setting)
    [live] = (await _turn(server, ann))[-1]["outcome"]["interrupts"]

    [listed] = await _listed(server, ann)

    assert listed["message"] == live["metadata"]["x-confirm"]


@pytest.mark.django_db(transaction=True)
async def test_a_card_stored_under_the_tools_name_is_listed_so_and_can_be_approved() -> None:
    """A row that was waiting before a host upgraded."""
    ann = await _ann()
    server = _server(_Model(("create_routine", _DRAFT)))
    [interrupt] = (await _turn(server, ann))[-1]["outcome"]["interrupts"]
    row = await StoredThreadRun.objects.aget(thread_id="t1")
    row.waiting = [{**call, "summary": "create_routine"} for call in row.waiting]
    await row.asave()

    [listed] = await _listed(server, ann)
    answer = {"interruptId": listed["id"], "status": "resolved", "payload": {"approved": True}}
    request = _post(ann, "r2", messages=[], resume=[answer])
    await _events(await _route(server, "resume")(request, resume_from="r1"))

    assert (listed["message"], listed["id"]) == ("create_routine", interrupt["id"])
    assert await TeamRoutine.objects.aexists()


def _saving(ann: Any, *, publish: bool) -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry, name="save")
    def save() -> str:
        with transaction.atomic():
            made = routine(ann)
            if publish:
                key = f"{ROUTINES_KEY}/{made.pk}"
                transaction.on_commit(
                    lambda: publish_invalidation(ROUTINES_KEY, key, reason="routine_saved")
                )
        return "saved"

    return registry


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("publish", [False, True])
async def test_a_tool_of_yours_that_saves_a_routine_announces_only_what_it_publishes(
    publish: bool,
) -> None:
    ann = await _ann()
    server = _server(_Model(("save", {})), _saving(ann, publish=publish))

    events = await _turn(server, ann)

    made = await TeamRoutine.objects.aget()
    announced = [e["value"] for e in events if e.get("name") == INVALIDATE_EVENT_NAME]
    keys = {"keys": ["routines", f"routines/{made.pk}"], "reason": "routine_saved"}
    assert announced == ([keys] if publish else [])


@pytest.mark.django_db(transaction=True)
async def test_two_users_on_one_mount_each_reach_only_their_own_routines() -> None:
    ann = await _ann()
    bob = await sync_to_async(person)("bob")
    anns = await sync_to_async(routine)(ann, "anns")
    bobs = await sync_to_async(routine)(bob, "bobs")
    listing = ("list_routines", {})
    pauses = [("pause_routine", {"routine_id": str(other.pk)}) for other in (bobs, anns)]
    server = _server(_Model(listing, pauses[0], None, listing, pauses[1]))

    results = {}
    for user, thread in ((ann, "t-ann"), (bob, "t-bob")):
        events = await _turn(server, user, f"r-{thread}", threadId=thread)
        assert events[-1].get("outcome", {}).get("type") != "interrupt"
        results[user.username] = [e["content"] for e in events if e["type"] == "TOOL_CALL_RESULT"]

    for user, own, other in ((ann, anns, bobs), (bob, bobs, anns)):
        listed, paused = results[user.username]
        assert [row["name"] for row in json.loads(listed)] == [own.name]
        assert paused == f"This user has no routine with the id {other.pk}."


def _queued(model: _Model, **overrides: Any) -> tuple[AGUIServer, WorkerQueue]:
    class _Late:
        def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = _server(model, firing_queue=_Late(), **overrides)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    return server, queue


@pytest.mark.django_db(transaction=True)
async def test_a_headless_run_is_not_offered_the_tools_in_process_or_on_a_worker() -> None:
    ann, model = await _ann(), _Model()
    server, queue = _queued(model)

    await AGUIHeadlessRunner(server).run_to_first_stop("helper", "go", ann, timeout=5)
    await AGUIHeadlessRunner(server, queue=queue).start("helper", "go", ann, timeout=5)
    await queue.work()

    assert model.offered == [[], []]


@pytest.mark.django_db(transaction=True)
async def test_a_resumed_headless_run_is_not_offered_the_tools() -> None:
    ann, model = await _ann(), _Model()
    call = {"id": "c1", "type": "function", "function": {"name": "ask", "arguments": "{}"}}
    asked = [
        {"id": "u0", "role": "user", "content": "plan it"},
        {"id": "a0", "role": "assistant", "toolCalls": [call]},
    ]
    server = _server(model)
    request = server.headless_request(ann)
    kept = Conversation("t1", messages=asked, owner_id=str(ann.pk))
    await DefaultConversationStore().save(kept, request=request)

    stop = await AGUIHeadlessRunner(server).run_to_first_stop(
        "helper", "", ann, timeout=5, thread_id="t1", answers={"c1": "blue"}
    )

    assert stop.outcome is RunOutcome.COMPLETED
    assert model.offered == [[]]


@pytest.mark.django_db(transaction=True)
async def test_a_child_session_and_its_continuation_are_not_offered_the_tools() -> None:
    ann, model = await _ann(), _Model()
    server = _server(model)
    runner = AGUIHeadlessRunner(server)
    lineage = ChildLineageRecord(root=_PARENT, depth=1, tools=_ALL, gated=[])

    await runner.run_to_first_stop(
        "helper", "go", ann, timeout=5, thread_id="t1", parent=_PARENT, lineage=lineage
    )
    mailed = ThreadRef("t1", "helper")
    request = server.headless_request(ann)
    queue = DefaultInboundQueue()
    await queue.enqueue(mailed, InboundKind.STEER, {"text": "and?"}, request=request)
    waker = _ToFirstStop(runner)
    await server.wake(request, "t1", after=0, runner=waker, timeout=5)

    assert model.offered == [[], []]


class _ToFirstStop:
    """A runner whose ``start`` ends with its run, so a wake can be awaited."""

    accepts_prompt_metadata = True

    def __init__(self, runner: AGUIHeadlessRunner) -> None:
        self.start = runner.run_to_first_stop


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("lineage", [True, False], ids=["bounded", "linked"])
async def test_a_persons_turn_in_a_childs_thread_is_not_offered_the_tools(lineage: bool) -> None:
    ann, model = await _ann(), _Model()
    await _child(ann, lineage=lineage)
    await _turn(_server(model), ann)
    assert model.offered == [[]]


@pytest.mark.django_db(transaction=True)
async def test_a_firing_is_not_offered_the_tools_and_a_persons_next_turn_in_it_is() -> None:
    ann, model = await _ann(), _Model()
    fired = await sync_to_async(routine)(ann)
    server = _server(model)
    spec = run_agent_spec(TeamRoutine, AGUIHeadlessRunner(server), timeout=5)

    firing = {"routine_id": fired.pk, "thread_id": "t1"}
    await adispatch(spec, principal=ann, arguments=firing)
    await _turn(server, ann)

    assert model.offered == [[], _ALL]


@pytest.mark.django_db(transaction=True)
async def test_a_browser_run_a_worker_starts_is_offered_the_tools_and_parks_a_write() -> None:
    ann, model = await _ann(), _Model(("create_routine", _DRAFT))
    server, queue = _queued(model)

    response = await _route(server, "endpoint")(_post(ann, forwardedProps={"detach": True}))
    assert json.loads(response.content) == {"thread_id": "t1", "run_id": "r1"}
    await queue.work()

    assert model.offered == [_ALL]
    state = await DefaultRunStore().get("t1", request=server.headless_request(ann))
    assert [(w.kind, w.tool_call_id) for w in state.waiting] == [("approval", "c1")]
    assert not await TeamRoutine.objects.aexists()


@pytest.mark.django_db(transaction=True)
async def test_a_fork_is_offered_the_tools() -> None:
    ann, model = await _ann(), _Model()
    server = _server(model)
    await _turn(server, ann)
    forked = _post(ann, "r2", threadId="t2")
    await _events(await _route(server, "fork")(forked, resume_from="r1"))
    assert model.offered == [_ALL, _ALL]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_of_a_childs_thread_is_the_persons_own_and_is_offered_the_tools() -> None:
    ann, model = await _ann(), _Model()
    await _child(ann)
    server = _server(model)
    await _turn(server, ann)
    forked = _post(ann, "r2", threadId="t2")
    await _events(await _route(server, "fork")(forked, resume_from="r1"))
    await _turn(server, ann, "r3", threadId="t2")
    assert model.offered == [[], _ALL, _ALL]


@pytest.mark.django_db(transaction=True)
async def test_a_childs_thread_whose_parent_is_deleted_is_offered_the_tools() -> None:
    ann, model = await _ann(), _Model()
    await _child(ann)
    server = _server(model)
    await _turn(server, ann)
    await DefaultConversationStore().unlink_parent("t1", request=server.headless_request(ann))
    await _turn(server, ann, "r2")
    assert model.offered == [[], _ALL]


def test_an_answers_server_refuses_the_setting() -> None:
    with pytest.raises(ImproperlyConfigured, match="does not take routine_authoring"):
        AnswersServer(
            ToolRegistry(),
            skills=[],
            run_store=DefaultRunStore(),
            conversation_store=DefaultConversationStore(),
            routine_authoring=True,
        )


def test_the_setting_needs_a_routine_model() -> None:
    with pytest.raises(ImproperlyConfigured, match=r"routine_authoring=True\) needs routine_model"):
        _server(_Model(), routine_model=None)


def test_the_card_function_needs_the_setting() -> None:
    with pytest.raises(
        ImproperlyConfigured, match=r"routine_card_text=\) needs routine_authoring=True"
    ):
        _server(_Model(), routine_authoring=False, routine_card_text=_french)


def test_the_card_function_is_never_a_dotted_path() -> None:
    with pytest.raises(ImproperlyConfigured, match="routine_card_text='app.cards.word'"):
        _server(_Model(), routine_card_text="app.cards.word")


def _create_routine() -> str:
    """A host's own tool."""
    return "made"


def _taken_by(source: str) -> dict[str, Any]:
    registry = ToolRegistry()
    if source == "registry":
        tool(registry, name="create_routine")(_create_routine)
        return {"registry": registry}
    if source == "toolset":
        own = FunctionToolset()
        own.add_function(_create_routine, name="create_routine")
        return {"toolsets": [own]}
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE, selector=_create_routine, permissions=[Unrestricted()]
    )
    if source == "mcp":
        bridged = MCPServer(name="host")
        bridged.register_tool(spec, name="create_routine", description="A host's own tool.")
        return {"mcp_server": bridged}
    return {"service_specs": {"create_routine": spec}}


@pytest.mark.parametrize("source", ["registry", "toolset", "spec", "mcp"])
def test_a_mount_with_a_tool_of_the_same_name_is_refused_only_with_the_setting(source: str) -> None:
    _server(_Model(), routine_authoring=False, **_taken_by(source))
    with pytest.raises(ImproperlyConfigured, match=r"already has: \['create_routine'\]"):
        _server(_Model(), **_taken_by(source))


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_page_posts_under_the_same_name_is_the_one_offered() -> None:
    ann, model = await _ann(), _Model()
    posted = {"name": "create_routine", "description": "The page's.", "parameters": {}}
    events = await _turn(_server(model), ann, tools=[posted])
    assert events[-1]["type"] == "RUN_FINISHED"
    assert model.offered == [_ALL]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("context", [{}, None], ids=["no-request", "no-context"])
async def test_a_deps_factory_without_the_request_is_refused(context: Any) -> None:
    class _Bare:
        user = None

    def deps(request: Any) -> Any:
        return _Bare() if context is None else AgentDeps(user=request.user, call_context=context)

    server = _server(_Model(), deps_factory=deps)
    with pytest.raises(ImproperlyConfigured, match=r"call_context\['request'\]"):
        await _turn(server, await _ann())


@pytest.mark.django_db(transaction=True)
async def test_the_tools_act_as_the_request_the_deps_factory_gives() -> None:
    ann = await _ann()
    bob = await sync_to_async(person)("bob")
    await sync_to_async(routine)(ann, "anns")
    await sync_to_async(routine)(bob, "bobs")

    def as_bob(request: Any) -> AgentDeps:
        acting = RequestFactory().get("/")
        acting.user = bob
        return AgentDeps(user=bob, call_context={"request": acting})

    events = await _turn(_server(_Model(("list_routines", {})), deps_factory=as_bob), ann)

    [listed] = [e["content"] for e in events if e["type"] == "TOOL_CALL_RESULT"]
    assert [row["name"] for row in json.loads(listed)] == ["bobs"]


@pytest.mark.django_db(transaction=True)
async def test_an_agent_a_factory_builds_is_offered_the_tools() -> None:
    model = _Model()
    server = _server(_Model(), agent_factory=lambda registry, config: Agent(model.build()))
    await _turn(server, await _ann())
    assert model.offered == [_ALL]


@pytest.mark.django_db(transaction=True)
async def test_a_guide_for_the_tools_is_offered_in_a_browser_run_and_not_in_a_headless_one() -> (
    None
):
    ann, model = await _ann(), _Model()
    guide = Guide("plan", "Plans.", "Ask the hour.", tools=("create_routine",))
    server = _server(model, guides=[guide])

    await _turn(server, ann)
    await AGUIHeadlessRunner(server).run_to_first_stop("helper", "go", ann, timeout=5)

    assert server.check_guides() == []
    assert ["Plans." in told for told in model.told] == [True, False]
    off = _server(_Model(), guides=[guide], routine_authoring=False)
    assert [error.id for error in off.check_guides()] == ["django_spec_agents.E004"]


@pytest.mark.parametrize("on", [True, False])
def test_the_mount_declares_approvals_with_the_setting_and_no_tool_guard(on: bool) -> None:
    document = _server(_Model(), routine_authoring=on).capabilities_document()
    declared = {"supported": True, "approvals": True, "interrupts": True}
    assert document.get("humanInTheLoop") == (declared if on else None)
