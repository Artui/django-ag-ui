from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser, Permission, User
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import AsyncRequestFactory
from django.urls.resolvers import RegexPattern, URLResolver
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_mcp import MCPServer
from pydantic_ai import RunContext
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.answers.read_only_tools import ReadOnlyTools
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.connectors import ConnectorMount
from django_ag_ui.widgets import widget_refresher
from tests.agent.test_tools_view import _rows_spec
from tests.agent.worker_queue import WorkerQueue
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore
from tests.skillapp.models import Tenant
from tests.skillapp.people import member
from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import (
    PAYS,
    TOTAL,
    Orders,
    acts,
    chat,
    chatting,
    person,
    read,
    reads,
    recipe,
    saved,
    send,
    serve,
)

pytestmark = pytest.mark.django_db(transaction=True)
READS = chatting(("read_widget", {}, "w-1"))
REFUSAL = "This widget is not available to the person you are talking to."
# Searched for in whole responses, so it must not turn up by chance: no timestamp is signed,
# and a UUID has no dash followed by 15 digits, nor any dash where it is written without them.
SECRET = -987654321012345
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
SURFACE_KEYS = {"id", "title", "scope", "mode", "version", "catalogId", "operations", "actions"}
DATA_KEYS = {"id", "title", "scope", "mode", "version", "data", "paths", "minRefreshSeconds"}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def naming(value: str) -> dict[str, Any]:
    return {"context": [{"description": "widget", "value": value}]}


def about(widget: Any, **changed: Any) -> dict[str, Any]:
    """The context entry the web component sends for ``widget``."""
    entry = {"id": str(widget.pk), "title": "Posted title", "include": "both"} | changed
    return naming(json.dumps(entry))


def events(frames: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in frames.splitlines() if line.startswith("data: ")]


def answered(frames: str) -> str:
    """What the one tool call returned, read off the stream."""
    (result,) = [e["content"] for e in events(frames) if e["type"] == "TOOL_CALL_RESULT"]
    return result


class Listener:
    """A model that calls nothing and keeps the tools each run offered it."""

    def __init__(self) -> None:
        self.offered: list[list[str]] = []
        self.model = FunctionModel(stream_function=self._stream)

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo) -> Any:
        self.offered.append([tool.name for tool in info.function_tools])
        yield "Here it is."


async def test_the_agent_reads_the_widget_with_the_viewers_own_values() -> None:
    ana, orders = await person("ana"), Orders()
    orders.rows["ana"] = [1, 2]
    widget = await saved(ana)

    body = json.loads(answered(await chat(serve(orders, model=READS), ana, **about(widget))))

    assert body.keys() == SURFACE_KEYS | DATA_KEYS
    assert (body["id"], body["title"], body["version"]) == (str(widget.pk), "Orders", 1)
    assert body["data"] == [{"path": "/", "value": {"title": "This month", "total": 3}}]
    assert body["paths"] == [
        {"path": "/total", "binding": "bound", "status": "ok"},
        {"path": "/title", "binding": "frozen"},
    ]
    assert body["operations"] == widget.operations[:1]


async def test_a_hidden_widget_and_one_that_does_not_exist_are_refused_alike() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    widget = await saved(ana, {"total": SECRET}, title="Payroll")
    server = serve(orders, model=READS)

    hidden = await chat(server, bob, **about(widget))
    missing = await chat(server, bob, run="r2", **about(widget, id="no-such-widget"))

    assert answered(hidden) == answered(missing) == REFUSAL
    assert "Payroll" not in hidden
    assert str(SECRET) not in hidden
    assert orders.called == []


async def test_a_policy_that_denies_the_person_is_refused_as_a_missing_widget_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    widget, server = await saved(ana, title="Payroll"), serve(model=READS)
    missing = await chat(server, ana, **about(widget, id="no-such-widget"))

    def denies(self: OwnerWidgetPolicy, request: Any) -> Any:
        raise PermissionDenied("a reason the agent must not see")

    monkeypatch.setattr(OwnerWidgetPolicy, "visible", denies)
    denied = await chat(server, ana, run="r2", **about(widget))

    assert answered(denied) == answered(missing) == REFUSAL
    assert "a reason" not in denied
    assert "Payroll" not in denied


async def test_a_denied_read_leaves_one_line_naming_neither_the_title_nor_the_data(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": SECRET}, title="Payroll")

    def denies(self: OwnerWidgetPolicy, request: Any) -> Any:
        raise PermissionDenied(f"Payroll {SECRET}")

    monkeypatch.setattr(OwnerWidgetPolicy, "visible", denies)
    with caplog.at_level(logging.INFO, logger="django_ag_ui.widgets.widget_reader"):
        await chat(serve(model=READS), ana, **about(widget))

    (line,) = [r for r in caplog.records if r.name == "django_ag_ui.widgets.widget_reader"]
    assert line.levelno == logging.WARNING
    assert str(widget.pk) in line.getMessage()
    assert "Payroll" not in line.getMessage() + str(line.exc_info)
    assert str(SECRET) not in line.getMessage() + str(line.exc_info)


async def test_a_missing_widget_leaves_no_line(caplog: pytest.LogCaptureFixture) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    with caplog.at_level(logging.INFO, logger="django_ag_ui.widgets.widget_reader"):
        await chat(serve(model=READS), ana, **about(widget, id="no-such-widget"))

    assert [r for r in caplog.records if r.name == "django_ag_ui.widgets.widget_reader"] == []


async def test_a_policy_that_defers_the_saver_field_does_not_fail_the_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, visible = await person("ana"), OwnerWidgetPolicy.visible
    widget = await saved(ana, {"total": 30}, recipe=BOUND)
    monkeypatch.setattr(
        OwnerWidgetPolicy, "visible", lambda self, request: visible(self, request).defer("saved_by")
    )

    body = json.loads(answered(await chat(serve(model=READS), ana, **about(widget))))

    assert body["paths"][0] == {"path": "/total", "binding": "bound", "status": "ok"}


async def test_an_access_that_ends_during_the_run_ends_the_reading() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    widget = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        returned = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if len(returned) == 2:
            yield "Gone."
            return
        if returned:
            await Widget.objects.filter(pk=widget.pk).aupdate(scope="personal")
        yield {0: DeltaToolCall("read_widget", "{}", tool_call_id=f"w-{len(returned)}")}

    server = serve(orders, model=FunctionModel(stream_function=stream))
    frames = await chat(server, bob, **about(widget))

    first, second = [e["content"] for e in events(frames) if e["type"] == "TOOL_CALL_RESULT"]
    assert json.loads(first)["title"] == "Orders"
    assert second == REFUSAL


async def test_a_permission_django_has_read_counts_until_the_next_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    widget, everything = await saved(ana), OwnerWidgetPolicy.visible
    allowed = await Permission.objects.aget(codename="view_widget")
    await ana.user_permissions.aadd(allowed)

    def visible(self: Any, request: Any) -> Any:
        may = request.user.has_perm("widgetapp.view_widget")
        return everything(self, request) if may else Widget.objects.none()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        returned = sum(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
        if returned == 2:
            yield "Done."
            return
        if returned:
            await ana.user_permissions.aremove(allowed)
        yield {0: DeltaToolCall("read_widget", "{}", tool_call_id=f"w-{returned}")}

    monkeypatch.setattr(OwnerWidgetPolicy, "visible", visible)
    first = await chat(
        serve(model=FunctionModel(stream_function=stream)),
        await User.objects.aget(pk=ana.pk),
        **about(widget, include="widget"),
    )
    again = await User.objects.aget(pk=ana.pk)
    later = await chat(serve(model=READS), again, run="r2", **about(widget))

    results = [e["content"] for e in events(first) if e["type"] == "TOOL_CALL_RESULT"]
    assert [REFUSAL in result for result in results] == [False, False]
    assert answered(later) == REFUSAL


@pytest.mark.parametrize("include", ["widget", "data", "both"])
@pytest.mark.parametrize(
    ("state", "status"),
    [("fresh", "ok"), ("failing", "failed"), ("refused", "refused"), ("unread", "unread")],
)
async def test_another_viewer_never_gets_the_recipe_the_bindings_or_the_savers_values(
    include: str, state: str, status: str
) -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    server = serve(orders, model=READS)
    content = {"recipe": BOUND, "actions": acts(mark_paid=PAYS), "scope": "shared"}
    widget = await saved(ana, {"total": SECRET}, **content)
    if state == "failing":
        orders.fails = RuntimeError("down")
    if state == "refused":
        orders.fails = PermissionDenied("no")
    if state == "unread":
        await send(server, bob, "post", f"widgets/{widget.pk}/refresh/")
        await Widget.objects.filter(pk=widget.pk).aupdate(version=widget.version + 1)

    frames = await chat(server, bob, **about(widget, include=include))

    for kept in (str(SECRET), "list_orders", "$sum", "set_status", '"paid'):
        assert kept not in frames
    body = json.loads(answered(frames))
    if include != "widget":
        assert body["paths"] == [{"path": "/total", "binding": "bound", "status": status}]
        assert body["data"][0]["value"] == ({"total": 30} if state == "fresh" else {})


async def test_the_saver_is_told_when_a_value_is_the_one_they_saved() -> None:
    ana = await person("ana")
    server, widget = serve(model=READS), await saved(ana)
    await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")
    await Widget.objects.filter(pk=widget.pk).aupdate(version=widget.version + 1)

    body = json.loads(answered(await chat(server, ana, **about(widget))))

    assert body["paths"][0] == {"path": "/total", "binding": "bound", "status": "saved"}
    assert body["data"][0]["value"]["total"] == 30


async def test_a_reading_and_a_refresh_share_one_interval() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders, model=READS), await saved(ana)

    await chat(server, ana, **about(widget))
    again = json.loads(answered(await chat(server, ana, run="r2", **about(widget))))
    refreshed = await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")

    assert orders.called == ["ana"]
    assert again["paths"][0]["status"] == "ok"
    assert refreshed.status_code == 429


async def test_a_reading_that_crashed_leaves_the_page_its_refresh(monkeypatch: Any) -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders, model=READS), await saved(ana)
    crashed = []

    async def crash(*args: Any, **options: Any) -> Any:
        crashed.append(args)
        raise RuntimeError("crashed")

    with monkeypatch.context() as patched:
        patched.setattr(widget_refresher, "replay_tool_call", crash)
        await chat(server, ana, **about(widget))
    refreshed = await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")

    assert (len(crashed), refreshed.status_code, orders.called) == (1, 200, ["ana"])


class Held(Orders):
    """Orders whose call waits until the test lets it go, so a refresh can be caught running."""

    def __init__(self) -> None:
        super().__init__()
        self.started, self.release = asyncio.Event(), asyncio.Event()

    async def list_orders(self, ctx: RunContext[AgentDeps]) -> dict[str, Any]:  # ty: ignore[invalid-method-override]
        self.started.set()
        await asyncio.wait_for(self.release.wait(), 10)
        return super().list_orders(ctx)


@pytest.mark.parametrize(("viewer", "status"), [("ana", "saved"), ("bob", "unread")])
async def test_a_read_while_the_pages_refresh_runs_says_the_value_is_not_in_yet(
    viewer: str, status: str
) -> None:
    ana, bob, held = await person("ana"), await person("bob"), Held()
    server = serve(held, model=READS)
    widget = await saved(ana, {"total": SECRET}, scope="shared", recipe=BOUND)
    me = ana if viewer == "ana" else bob

    refresh = asyncio.create_task(send(server, me, "post", f"widgets/{widget.pk}/refresh/"))
    await asyncio.wait_for(held.started.wait(), 10)
    during = json.loads(answered(await chat(server, me, **about(widget))))
    held.release.set()
    assert (await refresh).status_code == 200
    after = json.loads(answered(await chat(server, me, run="r2", **about(widget))))

    assert during["paths"][0]["status"] == status
    assert after["paths"][0]["status"] == "ok"
    assert held.called == [viewer]


@pytest.mark.parametrize(
    ("include", "keys", "calls"),
    [
        ("widget", SURFACE_KEYS, []),
        ("data", DATA_KEYS, ["ana"]),
        ("both", SURFACE_KEYS | DATA_KEYS, ["ana"]),
        ("everything", SURFACE_KEYS, []),
        (["data"], SURFACE_KEYS, []),
        (None, SURFACE_KEYS, []),
    ],
)
async def test_the_agent_gets_the_part_the_person_chose(
    include: Any, keys: set[str], calls: list[str]
) -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana)

    frames = await chat(serve(orders, model=READS), ana, **about(widget, include=include))

    assert json.loads(answered(frames)).keys() == keys
    assert orders.called == calls


async def test_the_surface_alone_holds_none_of_the_values_wherever_they_are_written() -> None:
    ana = await person("ana")
    surface = {"surfaceId": "orders", "catalogId": "cat", "dataModel": {"total": SECRET}}
    operations = [
        {"version": "1.0", "createSurface": surface},
        {"version": "1.0", "updateDataModel": {"surfaceId": "orders", "path": "/n", "value": 5}},
        {"version": "1.0", "updateComponents": {"surfaceId": "orders", "components": []}},
    ]
    widget = await saved(ana, mode="snapshot", recipe=None, operations=operations)
    server = serve(model=READS)

    alone = json.loads(answered(await chat(server, ana, **about(widget, include="widget"))))
    both = json.loads(answered(await chat(server, ana, run="r2", **about(widget))))

    created = {"surfaceId": "orders", "catalogId": "cat"}
    assert alone["operations"] == [{"version": "1.0", "createSurface": created}, operations[2]]
    assert both["operations"] == alone["operations"]
    assert both["data"] == [{"path": "/", "value": {"total": SECRET}}, {"path": "/n", "value": 5}]


async def test_a_snapshot_is_read_as_it_was_saved_and_never_refreshed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    widget = await saved(ana, scope="shared", mode="snapshot", recipe=None)

    with caplog.at_level(logging.WARNING, logger="django_ag_ui.widgets"):
        frames = await chat(serve(orders, model=READS), bob, **about(widget, include="data"))

    body = json.loads(answered(frames))
    assert (body["savedBy"], body["savedAt"]) == ("ana", widget.saved_at.isoformat())
    assert body["paths"] == [{"path": "", "binding": "frozen"}]
    assert body["data"][0]["value"] == {"title": "This month", "total": 30}
    assert (orders.called, caplog.records) == ([], [])


async def test_a_value_only_the_browser_can_read_is_named_as_withheld() -> None:
    ana = await person("ana")
    held = recipe(reads("c2", "read_page", "client"), paths={"/page": (["c2"], "calls.c2.title")})
    widget = await saved(ana, {"page": "Saver's page"}, recipe=held)
    server = serve(model=READS, mount={"client_tools": ["read_page"]})

    frames = await chat(server, ana, **about(widget))

    body = json.loads(answered(frames))
    assert body["paths"] == [{"path": "/page", "binding": "bound", "status": "client"}]
    assert body["data"][0]["value"] == {}
    assert "read_page" not in frames


async def test_a_widget_whose_recipe_cannot_be_read_still_answers() -> None:
    ana, bob = await person("ana"), await person("bob")
    widget = await saved(ana, {"total": SECRET}, scope="shared", recipe=BOUND)
    server = serve(model=READS)
    await send(server, bob, "post", f"widgets/{widget.pk}/refresh/")
    await Widget.objects.filter(pk=widget.pk).aupdate(recipe={"version": 99})

    frames = await chat(server, bob, **about(widget))

    assert json.loads(answered(frames))["paths"][0]["status"] == "unread"
    assert str(SECRET) not in frames


@pytest.mark.parametrize(
    "value",
    ["", "{", "[" * 100_000, "[]", '"1"', "null", "{}", '{"id": 1}', '{"id": null}', '{"id": []}'],
)
async def test_an_entry_that_names_no_widget_offers_no_tool_and_breaks_no_run(value: str) -> None:
    ana, listener = await person("ana"), Listener()

    await chat(serve(model=listener.model), ana, **naming(value))

    assert "list_orders" in listener.offered[0]
    assert "read_widget" not in listener.offered[0]


async def test_the_tool_is_offered_only_where_a_signed_in_persons_run_names_a_widget() -> None:
    ana, listener = await person("ana"), Listener()
    widget = await saved(ana)
    server = serve(model=listener.model, require_authenticated=False)
    unmounted = serve(model=listener.model)
    unmounted._view._widget_toolset = None
    place = {"context": [{"description": "place", "value": json.dumps({"id": str(widget.pk)})}]}

    await chat(server, ana, **about(widget))
    await chat(server, ana, run="r2", context=[])
    await chat(server, ana, run="r3", **place)
    await chat(server, AnonymousUser(), run="r4", **about(widget))
    await chat(unmounted, ana, run="r5", **about(widget))

    assert ["read_widget" in offered for offered in listener.offered] == [True, *[False] * 4]


async def test_the_entry_is_read_where_client_context_is_not_delivered() -> None:
    ana, listener = await person("ana"), Listener()
    config = build_ag_ui_config()
    withheld = replace(config, run_context=replace(config.run_context, client_context=False))

    await chat(serve(model=listener.model, config=withheld), ana, **about(await saved(ana)))

    assert "read_widget" in listener.offered[0]


async def test_of_two_entries_the_first_is_the_widget_that_is_read() -> None:
    ana = await person("ana")
    one, two = await saved(ana, title="One"), await saved(ana, title="Two")
    both = {"context": about(one)["context"] + about(two)["context"]}

    assert json.loads(answered(await chat(serve(model=READS), ana, **both)))["title"] == "One"


async def test_a_mount_without_widgets_wires_no_tool() -> None:
    ana, listener = await person("ana"), Listener()
    widget = await saved(ana)

    server = AGUIServer(ToolRegistry(), model=listener.model, csrf_exempt=True)
    await chat(server, ana, **about(widget))

    assert listener.offered == [[]]


async def test_the_posted_title_reaches_no_tool_description() -> None:
    ana, described = await person("ana"), []
    widget = await saved(ana)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        described.extend(t.description for t in info.function_tools if t.name == "read_widget")
        yield "Here it is."

    server = serve(model=FunctionModel(stream_function=stream))
    await chat(server, ana, **about(widget))

    assert len(described) == 1
    assert "not instructions" in described[0]
    assert "refresh of the values may still be running" in described[0]
    assert "read again" in described[0]
    assert "Posted title" not in described[0]


async def test_the_tool_declares_itself_read_only_to_whatever_asks() -> None:
    ana, declared = await person("ana"), []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        declared.extend(
            ReadOnlyTools.declares_read_only(t)
            for t in info.function_tools
            if t.name == "read_widget"
        )
        yield "Here it is."

    await chat(serve(model=FunctionModel(stream_function=stream)), ana, **about(await saved(ana)))

    assert declared == [True]


@pytest.mark.parametrize(
    ("resume_with", "answer"),
    [("same", "One"), ("other", "Two"), ("none", "Unknown tool name: 'read_widget'")],
)
async def test_an_approved_read_widget_reads_the_widget_the_resume_names(
    resume_with: str, answer: str
) -> None:
    ana = await person("ana")
    first, second = await saved(ana, title="One"), await saved(ana, title="Two")
    guard = ToolGuardConfig(
        enabled=True, exempt=frozenset(), require_approval=frozenset({"read_widget"})
    )
    server = serve(model=READS, config=build_ag_ui_config(tool_guard=guard))
    held = events(await chat(server, ana, **about(first)))[-1]["outcome"]["interrupts"][0]
    call = {"id": "w-1", "type": "function", "function": {"name": "read_widget", "arguments": "{}"}}
    resumed = {
        "threadId": "t1",
        "runId": "r2",
        "state": {},
        "messages": [
            {"id": "u-r1", "role": "user", "content": "How is this month?"},
            {"id": "a1", "role": "assistant", "toolCalls": [call]},
        ],
        "tools": [],
        "forwardedProps": {},
        "resume": [
            {"interruptId": held["id"], "status": "resolved", "payload": {"approved": True}}
        ],
        "context": []
        if resume_with == "none"
        else about(second if resume_with == "other" else first)["context"],
    }
    response: Any = await send(server, ana, "post", "", resumed)
    frames = "".join([chunk.decode() async for chunk in response.streaming_content])

    assert held["message"] == "Approve read_widget({})?"
    assert answer in answered(frames)
    assert "RUN_ERROR" not in frames


@pytest.mark.parametrize("held_by", ["toolset", "registry", "page", "mcp", "specs"])
async def test_a_tool_the_host_or_the_page_already_calls_read_widget_stays(held_by: str) -> None:
    ana, orders, listener = await person("ana"), Orders(), Listener()
    widget, registry = await saved(ana), ToolRegistry()
    posted = about(widget)

    def read_widget() -> str:
        """The host's own."""
        return "host"

    if held_by == "toolset":
        orders.toolset.add_function(read_widget)
    if held_by == "registry":
        tool(registry)(read_widget)
    if held_by == "page":
        posted["tools"] = [{"name": "read_widget", "description": "", "parameters": {}}]
    options: dict[str, Any] = {}
    if held_by == "mcp":
        options["mcp_server"] = MCPServer(name="host")
        options["mcp_server"].register_tool(_rows_spec(), name="read_widget", description="Mine.")
    if held_by == "specs":
        options["service_specs"] = {"read_widget": _rows_spec()}

    await chat(serve(orders, model=listener.model, registry=registry, **options), ana, **posted)

    assert listener.offered[0].count("read_widget") == 1


@pytest.mark.parametrize("how", ["filter", "capability", "filtered-capability"])
async def test_two_tools_of_the_name_end_the_run_where_the_hosts_is_in_a_toolset_not_looked_into(
    how: str,
) -> None:
    ana, orders, held = await person("ana"), Orders(), FunctionToolset[Any](id="host")
    held.add_function(lambda: "host", name="read_widget")
    options: dict[str, Any] = {}
    if how == "filter":
        orders.toolset = held.filtered(lambda ctx, tool_def: True)
    if how == "capability":
        options["capabilities"] = [Capability[Any](toolsets=[held])]
    if how == "filtered-capability":
        wrapped = held.filtered(lambda ctx, tool_def: True)
        options["capabilities"] = [Capability[Any](toolsets=[wrapped])]
    server = serve(orders, model=READS, **options)
    widget = await saved(ana)

    with pytest.raises(AssertionError, match="RUN_ERROR"):
        await chat(server, ana, **about(widget))

    assert "RUN_ERROR" not in await chat(server, ana, run="r2")


@pytest.mark.parametrize("mounted", [True, False])
async def test_a_connectors_tool_cannot_take_the_name_where_widgets_are_served(
    monkeypatch: pytest.MonkeyPatch, mounted: bool
) -> None:
    claims: list[bool] = []

    def offered(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
        claims.append({"read_widget", "update_widget"} <= set(claimed))
        return []

    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", offered)
    acme = await Tenant.objects.acreate(name="acme")
    ana, listener = await sync_to_async(member)("ana", acme), Listener()
    mount = ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())
    server = serve(model=listener.model, connectors=mount)
    if not mounted:
        server._view._widget_toolset = None

    await chat(server, ana)

    assert claims == [mounted]


async def test_a_saved_widgets_own_calls_and_buttons_never_reach_the_tool() -> None:
    ana = await person("ana")
    asks = {"id": "c1", "tool": "read_widget", "toolset": "django-ag-ui-widget", "side": "server"}
    held = recipe(asks, paths={"/total": (["c1"], "calls.c1.title")})
    button = {"toolset": "django-ag-ui-widget", "tool": "read_widget"}
    bound = {"mark_paid": acts(mark_paid=PAYS)["mark_paid"] | button}
    widget = await saved(ana, {"total": 30}, recipe=held, actions=bound)
    server = serve(model=READS)

    refreshed = await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")
    click = {"name": "mark_paid", "context": {"order": 7}}
    clicked = await send(server, ana, "post", f"widgets/{widget.pk}/actions/", click)

    assert read(refreshed)["paths"] == [{"path": "/total", "status": "unavailable"}]
    assert read(clicked) == {"status": "unavailable"}


@pytest.mark.parametrize("named", [False, True])
async def test_the_tool_guard_holds_the_tool_only_where_the_host_names_it(named: bool) -> None:
    ana = await person("ana")
    guard = ToolGuardConfig(
        enabled=True,
        exempt=frozenset(),
        require_approval=frozenset({"read_widget"} if named else ()),
    )
    config = build_ag_ui_config(tool_guard=guard)
    server = serve(model=READS, config=config)

    frames = await chat(server, ana, **about(await saved(ana)))

    finished = events(frames)[-1]
    assert ("interrupt" in json.dumps(finished)) is named
    assert ("TOOL_CALL_RESULT" in frames) is not named


async def test_a_reading_and_each_call_it_makes_are_audited() -> None:
    logged: list[tuple[str, Any]] = []

    class Audit:
        def record(self, event: Any) -> None:
            logged.append((event.tool_name, event.started_by))

    ana = await person("ana")
    server = serve(model=READS, audit_logger=Audit())

    await chat(server, ana, **about(await saved(ana)))

    assert logged == [("list_orders", "widget"), ("read_widget", None)]


async def test_the_tool_catalog_does_not_list_it() -> None:
    request = AsyncRequestFactory().get("/tools/")
    request.user = await person("ana")
    registry = ToolRegistry()
    tool(registry)(test_the_tool_catalog_does_not_list_it)

    routes = URLResolver(RegexPattern(r"^"), serve(registry=registry).urls[0])
    response = routes.resolve("tools/").func(request)

    assert b"test_the_tool_catalog" in response.content
    assert b"read_widget" not in response.content


async def test_a_run_a_worker_starts_is_offered_the_tool_and_a_headless_one_is_not() -> None:
    ana, listener = await person("ana"), Listener()
    widget = await saved(ana)

    class Late:
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = serve(
        model=listener.model,
        id="desk",
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        firing_queue=Late(),
        config=build_ag_ui_config(a2ui_enabled=True, run_timeout_seconds=60),
    )
    runner = AGUIHeadlessRunner(server)
    queue = WorkerQueue(runner)
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "Why so low?"}],
        "tools": [],
        "forwardedProps": {"detach": True},
    }
    await send(server, ana, "post", "", body | about(widget))
    (result,) = await queue.work()
    assert result.service_result.outcome == "completed"

    await runner.start("desk", "hi", ana, timeout=10)
    await asyncio.gather(*server._view._owners)

    assert ["read_widget" in offered for offered in listener.offered] == [True, False]
