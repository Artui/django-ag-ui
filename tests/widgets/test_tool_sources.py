from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset, snapshot_tool
from django_spec_mcp import MCPServer
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import Capability, DynamicCapability
from pydantic_ai.toolsets import FunctionToolset, WrapperToolset

from django_ag_ui.connectors import ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member
from tests.widgetapp.models import Widget
from tests.widgetapp.people import (
    READ,
    TOTAL,
    WITH_BUTTONS,
    Compiler,
    asking,
    chat,
    chatting,
    person,
    read,
    send,
    serve,
    shown,
)

pytestmark = pytest.mark.django_db(transaction=True)
MODEL = chatting(("look", {"a": 30}, "call-1"), ("render_a2ui", WITH_BUTTONS, "draw-1"))
REFRESHED = {"paths": [{"path": "/total", "status": "ok", "value": 30}], "version": 1}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def _look(*, a: int) -> dict[str, Any]:
    return {"rows": [{"total": a}]}


class _Specs:
    """One selector and one service, and what the service was called with."""

    def __init__(self) -> None:
        self.paid: list[int] = []
        allowed = [Unrestricted()]
        self.look = SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_look,
            reads=Parameters.of(Parameter("a", "integer", required=True)),
            permissions=allowed,
        )
        self.pay = ServiceSpec(
            service=self._pay,
            reads=Parameters.of(Parameter("order", "integer", required=True)),
            permissions=allowed,
            atomic=False,
        )

    def _pay(self, *, order: int) -> dict[str, Any]:
        self.paid.append(order)
        return {}

    def served(self, route: str) -> dict[str, Any]:
        if route == "service_specs":
            return {"service_specs": {"look": self.look, "pay": self.pay}}
        server = MCPServer(name="orders")
        server.register_tool(self.look, name="look", description="Look.")
        server.register_tool(self.pay, name="pay", description="Pay.")
        return {"mcp_server": server}


def _looking() -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset(id="looking")
    toolset.add_function(_look, name="look", metadata=READ)
    return toolset


async def _save_and_refresh(server: Any, user: Any) -> tuple[Widget, Any]:
    await chat(server, user)
    response = await send(server, user, "post", "widgets/", asking())
    assert response.status_code == 201, read(response)
    widget = await Widget.objects.aget()
    return widget, read(await send(server, user, "post", f"widgets/{widget.pk}/refresh/"))


@pytest.mark.parametrize("route", ["service_specs", "mcp_server"])
async def test_a_widget_saves_refreshes_and_acts_over_a_mounts_specs(route: str) -> None:
    ana, specs = await person("ana"), _Specs()
    proposed = {
        "action": "mark_paid",
        "tool": "pay",
        "fixed": [],
        "context": [{"argument": "order", "key": "order"}],
    }
    server = serve(
        model=MODEL,
        compiler=Compiler({"/total": TOTAL}, binds=[proposed]).model,
        mount={"action_tools": ["pay"]},
        **specs.served(route),
    )

    widget, refreshed = await _save_and_refresh(server, ana)
    assert refreshed == REFRESHED
    detail = read(await send(server, ana, "get", f"widgets/{widget.pk}/"), "detail")
    assert shown(detail)["total"] == 30

    click = {
        "name": "mark_paid",
        "surfaceId": "orders",
        "sourceComponentId": "pay",
        "timestamp": "2026-12-14T09:00:00Z",
        "context": {"order": 7},
    }
    path = f"widgets/{widget.pk}/actions/"
    asked = read(await send(server, ana, "post", path, click), "actioned")
    assert (asked["status"], specs.paid) == ("consent", [])
    agreed = click | {"consent": asked["consent"]["token"]}
    assert read(await send(server, ana, "post", path, agreed)) == {"status": "ok"}
    assert specs.paid == [7]


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("route", ["capabilities", "agent_factory"])
async def test_a_widget_reads_through_the_toolset_a_capability_brings(
    route: str, named: bool
) -> None:
    ana = await person("ana")
    brings = [
        Capability[Any](id="looks" if named else None, toolsets=[_looking()]),
        Capability[Any](instructions="Be brief."),
    ]
    options: dict[str, Any] = {"capabilities": brings}
    if route == "agent_factory":
        options = {
            "agent_factory": lambda registry, config: Agent(
                MODEL, deps_type=AgentDeps, capabilities=brings
            )
        }
    server = serve(model=MODEL, compiler=Compiler({"/total": TOTAL}).model, **options)

    _, refreshed = await _save_and_refresh(server, ana)

    assert refreshed == REFRESHED


async def test_a_refresh_never_runs_a_capability_that_became_a_function() -> None:
    ana, ran, audit = await person("ana"), [], _Audit()
    looks = Capability[Any](toolsets=[_looking()])

    def brought(ctx: RunContext[Any]) -> Capability[Any]:
        ran.append(ctx)
        return looks

    compiler = Compiler({"/total": TOTAL}).model
    await _save_and_refresh(serve(model=MODEL, compiler=compiler, capabilities=[looks]), ana)
    cache.clear()
    later = DynamicCapability[Any](brought, id="looking")
    server = serve(model=MODEL, compiler=compiler, capabilities=[later], audit_logger=audit)
    widget = await Widget.objects.aget()

    refreshed = read(await send(server, ana, "post", f"widgets/{widget.pk}/refresh/"))

    assert refreshed == {"paths": [{"path": "/total", "status": "unavailable"}], "version": 1}
    assert ran == []
    assert "a capability given as a function" in audit.events[-1].error


class _Watching(WrapperToolset[Any]):
    """Notes whether each step of a call is told of the capabilities the agent has."""

    told: ClassVar[list[tuple[str, list[str]]]] = []

    async def for_run(self, ctx: RunContext[Any]) -> Any:
        self.told.append(("for_run", list(ctx.capabilities)))
        return await super().for_run(ctx)

    async def for_run_step(self, ctx: RunContext[Any]) -> Any:
        self.told.append(("for_run_step", list(ctx.capabilities)))
        return await super().for_run_step(ctx)

    async def get_tools(self, ctx: RunContext[Any]) -> Any:
        self.told.append(("get_tools", list(ctx.capabilities)))
        return await super().get_tools(ctx)

    async def call_tool(self, name: str, tool_args: Any, ctx: RunContext[Any], tool: Any) -> Any:
        self.told.append(("call_tool", list(ctx.capabilities)))
        return await super().call_tool(name, tool_args, ctx, tool)


async def test_every_step_of_a_widgets_call_is_told_of_the_agents_capabilities() -> None:
    ana = await person("ana")
    brings = [
        Capability[Any](id="looks", toolsets=[_Watching(_looking())]),
        Capability[Any](instructions="Be brief."),
        Capability[Any](instructions="Be kind."),
    ]
    server = serve(model=MODEL, compiler=Compiler({"/total": TOTAL}).model, capabilities=brings)
    widget, _ = await _save_and_refresh(server, ana)
    cache.clear()
    _Watching.told.clear()

    await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")

    assert {step for step, _ in _Watching.told} == {
        "for_run",
        "for_run_step",
        "get_tools",
        "call_tool",
    }
    assert all("looks" in ids and len(ids) >= 3 for _, ids in _Watching.told), _Watching.told


@dataclass
class _Desk(AgentDeps):
    desk: str = ""


class _Audit:
    def __init__(self) -> None:
        self.named: list[str] = []
        self.events: list[Any] = []

    def record(self, event: Any) -> None:
        self.named.append(event.tool_name)
        self.events.append(event)


async def test_a_widgets_calls_carry_the_mounts_deps_and_reach_its_audit_logger() -> None:
    ana, audit = await person("ana"), _Audit()
    desks: list[str] = []
    toolset: FunctionToolset[Any] = FunctionToolset(id="looking")

    @toolset.tool(metadata=READ)
    def look(ctx: RunContext[_Desk], a: int) -> dict[str, Any]:
        desks.append(ctx.deps.desk)
        return _look(a=a)

    server = serve(
        model=MODEL,
        compiler=Compiler({"/total": TOTAL}, binds=[]).model,
        mount={"action_tools": ["set_status"]},
        capabilities=[Capability[Any](toolsets=[toolset])],
        deps_factory=lambda request: _Desk(user=request.user, desk="north"),
        audit_logger=audit,
    )
    await chat(server, ana)
    desks.clear()
    audit.named.clear()

    await send(server, ana, "post", "widgets/", asking())
    widget = await Widget.objects.aget()
    assert {"widget.compile", "widget.bind_actions"} <= set(audit.named)
    audit.named.clear()
    desks.clear()
    await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")

    assert (audit.named, desks) == (["look"], ["north"])


async def test_a_widget_reads_through_a_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _looking()

    def offered(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
        return [
            ConnectorToolset(
                source,
                connector_id=str(row.pk),
                prefix="linear",
                host="linear.example",
                allowed=frozenset({"look"}),
                approved=frozenset({snapshot_tool(source.tools["look"].tool_def)}),
                always_allowed=frozenset({"look"}),
                claimed=frozenset(claimed),
                limits=ConnectorLimits(),
            )
            for row in policy.visible(request)
        ]

    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", offered)
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    await sync_to_async(connector)(acme, "Linear", ann, url="https://linear.example/mcp")
    server = serve(
        model=chatting(
            ("linear__look", {"a": 30}, "call-1"), ("render_a2ui", WITH_BUTTONS, "draw-1")
        ),
        compiler=Compiler({"/total": TOTAL}).model,
        connectors=ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()),
        mount={"read_only_tools": ["linear__look"]},
    )

    _, refreshed = await _save_and_refresh(server, ann)

    assert refreshed == REFRESHED
