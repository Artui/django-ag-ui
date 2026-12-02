from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import RequestFactory
from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset, snapshot_tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.connectors import CONNECTOR_FIELD, ConnectorMount
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)


def _lookup(query: str) -> str:
    """Look a thing up."""
    return f"found {query}"


def _server() -> FunctionToolset[Any]:
    return FunctionToolset([_lookup], id="server")


def _resolver(offered: list[list[str]]) -> Any:
    def connector_toolsets(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
        server = _server()
        built = []
        for row in policy.visible(request):
            offered.append(sorted(claimed))
            built.append(
                ConnectorToolset(
                    server,
                    connector_id=str(row.pk),
                    prefix="linear",
                    host="linear.example",
                    allowed=frozenset({"_lookup"}),
                    approved=frozenset({snapshot_tool(server.tools["_lookup"].tool_def)}),
                    always_allowed=frozenset(),
                    claimed=frozenset(claimed),
                    limits=ConnectorLimits(),
                )
            )
        return built

    return connector_toolsets


def _calling(seen: list[list[str]], name: str = "linear___lookup") -> FunctionModel:
    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        seen.append(sorted(tool.name for tool in info.function_tools))
        yield {0: DeltaToolCall(name=name, json_args='{"query": "q"}', tool_call_id="c1")}

    return FunctionModel(stream_function=stream)


def _frames(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]


async def _run(
    user: Any, seen: list[list[str]], *, mounted: bool = True, name: str = "linear___lookup"
) -> list[dict[str, Any]]:
    mount = ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()) if mounted else None
    model = _calling(seen, name)
    view = DjangoAGUIView(ToolRegistry(), model=model, connectors=mount, csrf_exempt=False)
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "look it up"}],
        "tools": [{"name": "client_tool", "description": "", "parameters": {}}],
        "context": [],
        "forwardedProps": {},
    }
    request = RequestFactory().post("/agent/", data=body, content_type="application/json")
    request.user = user
    return _frames(await _drain(await view(request)))


async def test_a_connector_tool_call_names_its_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    from asgiref.sync import sync_to_async

    offered: list[list[str]] = []
    monkeypatch.setattr(
        "django_ag_ui.connectors.run_connectors.connector_toolsets", _resolver(offered)
    )
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    linear = await sync_to_async(connector)(acme, "Linear", ann, url="https://linear.example/mcp")
    seen: list[list[str]] = []
    frames = await _run(ann, seen)
    named = {
        "id": str(linear.pk),
        "name": "Linear",
        "host": "linear.example",
        "editable": True,
        "sharedCredential": False,
    }
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    assert start["toolCallName"] == "linear___lookup"
    assert start["metadata"][CONNECTOR_FIELD] == named
    finished = next(frame for frame in frames if frame["type"] == "RUN_FINISHED")
    interrupt = finished["outcome"]["interrupts"][0]
    assert interrupt["metadata"][CONNECTOR_FIELD] == named
    assert seen == [["client_tool", "linear___lookup"]]
    assert {"client_tool", "read_attachment", "render_a2ui"} <= set(offered[0])


async def test_a_members_approval_for_a_team_connector_is_not_editable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from asgiref.sync import sync_to_async

    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", _resolver([]))
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    team = await sync_to_async(connector)(
        acme, "Team Docs", url="https://linear.example/mcp", shared_credential=True
    )
    frames = await _run(ann, [])
    finished = next(frame for frame in frames if frame["type"] == "RUN_FINISHED")
    stamped = finished["outcome"]["interrupts"][0]["metadata"][CONNECTOR_FIELD]
    assert (stamped["id"], stamped["editable"], stamped["sharedCredential"]) == (
        str(team.pk),
        False,
        True,
    )


async def test_a_mount_without_connectors_never_enters_the_stamp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from asgiref.sync import sync_to_async

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the connector stamp ran without connectors")

    monkeypatch.setattr("django_ag_ui.agent.agent_session.stamp_connector_calls", refuse)
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    seen: list[list[str]] = []
    frames = await _run(ann, seen, mounted=False, name="client_tool")
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    assert start["toolCallName"] == "client_tool"
    assert "metadata" not in start
    assert frames[-1]["type"] == "RUN_FINISHED"


def test_the_real_resolver_reads_the_rows_once_and_asks_the_policy() -> None:
    from django_ag_ui.connectors.run_connectors import RunConnectors

    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann, always_allowed_tools=["search"])
    team = connector(acme, "Team Docs", always_allowed_tools=["search"])
    connector(acme, "Off", ann, enabled=False)
    request = RequestFactory().post("/agent/")
    request.user = ann
    run = RunConnectors(
        ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()), request, {"x"}
    )
    built, names = run._resolve()
    assert [(t.connector_id, t.prefix, t.always_allowed) for t in built] == [
        (str(mine.pk), "linear", frozenset({"search"})),
        (str(team.pk), "team_docs", frozenset()),
    ]
    assert names[str(mine.pk)] == {"name": "Linear", "editable": True, "sharedCredential": False}
    assert names[str(team.pk)]["editable"] is False
    assert built[0].claimed == frozenset({"x"})


def test_the_listed_policy_delegates_the_writes() -> None:
    from django_ag_ui.connectors.run_connectors import _Listed

    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    request = RequestFactory().get("/")
    request.user = ann
    listed = _Listed(TenantConnectorPolicy(), [])
    fresh = listed.new_connector(request)
    assert (fresh.owner, listed.can_write(request, fresh)) == (ann, True)
    assert list(listed.visible(request)) == []
