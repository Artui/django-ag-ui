from __future__ import annotations

import asyncio
import importlib
import json
import time
from datetime import UTC, datetime
from typing import Any

import django_spec_agents.connectors as connectors_module
import httpx2
import pytest
from asgiref.sync import async_to_sync
from django.core.handlers.asgi import ASGIHandler
from django.test import RequestFactory
from django.urls import clear_url_caches, path
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorLimits,
    ConnectorToolset,
    TokenPair,
    snapshot_tool,
)
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from django_spec_agents.policy.audit.types.call_clearance import CallClearance
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from django_spec_mcp.types.ui_visibility import UIVisibility
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPToolset as LeafServer
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.mcp_apps_view import MCPAppsView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount
from django_ag_ui.connectors import utils as ag_ui_utils
from django_ag_ui.connectors.utils import list_server_tools
from django_ag_ui.persistence.utils import messages_from_jsonable
from tests.agent.test_agui_view import _drain
from tests.agent.test_mcp_apps_route import _apps_server
from tests.agent.test_stored_ids_match_the_stream import _Store
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import BrokenStore, FakeFlow, MemoryStore, connector
from tests.move_the_clock_on import move_the_clock_on
from tests.raise_quoting_a_key import KEY, RAISED, raise_quoting_a_key
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

URL = "https://mcp.example.com/mcp/"
VIEW = "ui://remote/board"
MISSING = "ui://remote/missing"
HTML = "<!doctype html><title>board</title>"
_real_client = connectors_module.connector_http_client
server_module = importlib.import_module("django_spec_agents.connectors.utils")
urlpatterns: list[Any] = []


def _board(*, word: str) -> dict[str, Any]:
    return {"word": word}


def _move(*, card: str) -> dict[str, Any]:
    return {"moved": card}


class _Wire:
    def __init__(self) -> None:
        self.clients: list[httpx2.AsyncClient] = []
        self.methods: list[str] = []
        self.used: set[int] = set()

    def client(self, url_policy: Any) -> httpx2.AsyncClient:
        inner = httpx2.ASGITransport(app=ASGIHandler())
        wire = self
        index = len(self.clients)

        class _Counting(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
                wire.used.add(index)
                if request.method == "POST":
                    wire.methods.append(json.loads(await request.aread()).get("method", ""))
                return await inner.handle_async_request(request)

        made = _real_client(url_policy, lambda: _Counting())
        self.clients.append(made)
        return made


@pytest.fixture(autouse=True)
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> _Wire:
    server = MCPServer(name="remote", auth_backend=AllowAnyBackend())
    server.register_ui_resource(name="board", uri=VIEW, html=HTML)
    spec = ServiceSpec(
        service=_board,
        reads=Parameters.of(Parameter("word", "string", required=True)),
        permissions=[Unrestricted()],
        atomic=False,
    )
    server.register_tool(spec, name="board", description="b.", ui=UIToolMeta(resource_uri=VIEW))
    move = ServiceSpec(
        service=_move,
        reads=Parameters.of(Parameter("card", "string", required=True)),
        permissions=[Unrestricted()],
        atomic=False,
    )
    app_only = UIToolMeta(resource_uri=VIEW, visibility=(UIVisibility.APP,))
    server.register_tool(move, name="move", description="Move a card.", ui=app_only)
    urlpatterns[:] = [path("mcp/", server.async_urls)]
    settings.ROOT_URLCONF = __name__
    clear_url_caches()
    recorded = _Wire()
    monkeypatch.setattr(server_module, "connector_http_client", recorded.client)
    monkeypatch.setattr(ag_ui_utils, "connector_http_client", recorded.client)
    return recorded


class _Audit:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def record(self, event: Any) -> None:
        self.events.append(event)


def _setup(
    *,
    views: bool = True,
    store: MemoryStore | None = None,
    policy: TenantConnectorPolicy | None = None,
    **fields: Any,
) -> Any:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    fields.setdefault("url", URL)
    fields.setdefault("allowed_tools", ["board"])
    row = connector(acme, "Remote", ann, **fields)
    row.set_approved_tools([ApprovedTool("board", "h", view_uri=VIEW)])
    row.save()
    store = store or MemoryStore()
    store.held.setdefault((row.pk, ann.pk), "token")
    audit = _Audit()
    mount = ConnectorMount(policy or TenantConnectorPolicy(), store, FakeFlow(), views=views)
    view = MCPAppsView(lambda: [], connectors=mount, audit_logger=audit, csrf_exempt=True)
    return view, ann, row, audit


def _ask(view: Any, user: Any, row: Any, uri: str = VIEW, method: str = "resources/read") -> Any:
    params = {"uri": uri} if method == "resources/read" else {"name": "board", "arguments": {}}
    body = {"serverId": f"connector-{row.pk}", "method": method, "params": params}
    return json.loads(async_to_sync(view)(request_as(user, "post", body)).content)


def test_an_approved_view_is_read_as_the_caller_and_audited_with_the_connector(
    wire: _Wire,
) -> None:
    view, ann, row, audit = _setup()
    answer = _ask(view, ann, row)
    (item,) = answer["result"]["contents"]
    assert (item["uri"], item["text"]) == (VIEW, HTML)
    shown = json.loads(audit.events[0].arguments_repr)
    assert shown["connector"] == {"id": str(row.pk), "host": "mcp.example.com"}
    assert (audit.events[0].tool_name, audit.events[0].success) == ("mcp_apps.resources/read", True)
    assert (audit.events[0].user_id, audit.events[0].clearance) == (str(ann.pk), None)


def test_a_view_load_opens_one_mcp_session_and_closes_its_client(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    assert "result" in _ask(view, ann, row)
    assert wire.methods.count("server/discover") == 1
    assert [client.is_closed for client in wire.clients] == [True]


def test_with_views_off_a_connector_server_is_refused(wire: _Wire) -> None:
    view, ann, row, _ = _setup(views=False)
    assert _ask(view, ann, row)["error"]["code"] == -32602
    assert wire.methods == []


def test_a_view_route_without_connectors_refuses_a_connector_server() -> None:
    _, ann, row, _ = _setup()
    bare = MCPAppsView(lambda: [], csrf_exempt=True)
    assert _ask(bare, ann, row)["error"]["code"] == -32602


def test_a_uri_other_than_an_approved_view_is_refused_by_the_toolset(wire: _Wire) -> None:
    view, ann, row, audit = _setup()
    error = _ask(view, ann, row, uri="ui://remote/other")["error"]
    assert error["code"] == -32602
    assert "not the view of a tool this connector allows" in error["message"]
    assert audit.events[0].success is False


def _approve_move(row: Any, *, allowed: bool = True) -> None:
    (move,) = [t for t in async_to_sync(list_server_tools)(row, "token") if t.name == "move"]
    row.set_approved_tools([*row.get_approved_tools(), snapshot_tool(move)])
    row.allowed_tools = [*row.allowed_tools, "move"] if allowed else row.allowed_tools
    row.save()


def _call(view: Any, user: Any, row: Any, server_id: str | None = None, **params: Any) -> Any:
    params = {"name": "move", "arguments": {"card": "c1"}} | params
    body = {"serverId": server_id or f"connector-{row.pk}", "method": "tools/call"}
    return json.loads(
        async_to_sync(view)(request_as(user, "post", {**body, "params": params})).content
    )


def test_an_approved_app_only_tool_is_called_through_the_connector_and_audited(
    wire: _Wire,
) -> None:
    view, ann, row, audit = _setup()
    _approve_move(row)
    result = _call(view, ann, row)["result"]
    assert result["structuredContent"] == {"moved": "c1"}
    assert result["isError"] is False
    assert wire.methods.count("tools/call") == 1
    by_name = {event.tool_name: event for event in audit.events}
    shown = json.loads(by_name["mcp_apps.tools/call"].arguments_repr)
    assert shown["connector"] == {"id": str(row.pk), "host": "mcp.example.com"}
    called = by_name["remote__move"]
    assert (called.started_by, called.connector_id, called.success) == ("view", str(row.pk), True)
    assert called.connector_host == "mcp.example.com"
    assert {name: (e.user_id, e.clearance) for name, e in by_name.items()} == {
        "remote__move": (str(ann.pk), CallClearance.APPROVED),
        "mcp_apps.tools/call": (str(ann.pk), CallClearance.APPROVED),
    }


def test_a_tool_call_goes_through_call_tool_for_view(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, ann, row, _ = _setup()
    seen: list[Any] = []

    async def recorded(self: Any, name: str, arguments: Any, **kwargs: Any) -> Any:
        seen.append((type(self), name, arguments, kwargs["ip_address"]))
        return {"content": [], "isError": False}

    monkeypatch.setattr(ConnectorToolset, "call_tool_for_view", recorded)
    assert _call(view, ann, row)["result"] == {"content": [], "isError": False}
    ((kind, name, arguments, ip),) = seen
    assert issubclass(kind, ConnectorToolset)
    assert (name, arguments, ip) == ("move", {"card": "c1"}, "127.0.0.1")


@pytest.mark.parametrize("allowed", [True, False])
def test_a_tool_the_connector_does_not_allow_or_approve_is_refused_by_the_toolset(
    wire: _Wire, allowed: bool
) -> None:
    view, ann, row, audit = _setup()
    if allowed:
        row.allowed_tools = [*row.allowed_tools, "move"]
        row.save()
    else:
        _approve_move(row, allowed=False)
    error = _call(view, ann, row)["error"]
    assert error["code"] == -32602
    assert ("not approved" if allowed else "not one this connector allows") in error["message"]
    assert "tools/call" not in wire.methods


def test_with_views_off_a_tool_call_is_refused(wire: _Wire) -> None:
    view, ann, row, _ = _setup(views=False)
    _approve_move(row)
    methods = list(wire.methods)
    assert _call(view, ann, row)["error"]["code"] == -32602
    assert wire.methods == methods


def test_a_tool_call_needs_a_name(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    error = _call(view, ann, row, name=5)["error"]
    assert error == {"code": -32602, "message": "params.name must be a string"}
    assert wire.methods == []


class _FirstParty:
    id = "connector-99"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def apply(self, visitor: Any) -> None:
        visitor(self)

    async def call_tool_for_app(self, name: str, arguments: Any) -> Any:
        self.calls.append(name)
        return {"content": []}


def test_a_connector_server_id_no_connector_stamped_never_reaches_a_first_party_toolset(
    wire: _Wire,
) -> None:
    _, ann, row, audit = _setup()
    first_party = _FirstParty()
    mount = ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow(), views=True)
    view = MCPAppsView(lambda: [first_party], connectors=mount, csrf_exempt=True)
    assert _call(view, ann, row, server_id="connector-99")["error"]["code"] == -32602
    assert first_party.calls == []


def test_an_unconnected_credential_names_the_connector_on_a_call(wire: _Wire) -> None:
    store = MemoryStore()
    view, ann, row, _ = _setup(store=store)
    _approve_move(row)
    store.held.clear()
    error = _call(view, ann, row)["error"]
    assert error == {"code": -32001, "message": "Connect Remote to use this view"}


def test_a_credential_that_cannot_be_read_asks_to_sign_in_again_on_a_call(wire: _Wire) -> None:
    store = BrokenStore()
    view, ann, row, audit = _setup(store=store)
    _approve_move(row)
    store.broken.add(row.pk)
    error = _call(view, ann, row)["error"]
    assert error == {"code": -32001, "message": "Sign in to Remote again to use this view"}
    assert KEY not in audit.events[-1].error
    assert audit.events[-1].error == f"-32001: RuntimeError, ValueError {RAISED}"


def test_the_call_deadline_bounds_the_credential_refresh_of_a_call(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemoryStore()
    view, ann, row, _ = _setup(store=store)
    _approve_move(row)
    due = datetime(2000, 1, 1, tzinfo=UTC)
    store.held[(row.pk, ann.pk)] = _SlowPair(access_token="a", refresh_token="r", expires_at=due)
    limited = classmethod(lambda cls: ConnectorLimits(call_timeout=0.05))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)
    error = _call(view, ann, row)["error"]
    assert error == {"code": -32603, "message": "Remote did not answer within 0.05 seconds"}


def test_any_other_call_failure_names_the_connector_and_the_tool(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, ann, row, audit = _setup()

    async def broken(self: Any, name: str, arguments: Any, **kwargs: Any) -> Any:
        raise_quoting_a_key()

    monkeypatch.setattr(ConnectorToolset, "call_tool_for_view", broken)
    error = _call(view, ann, row)["error"]
    assert error == {"code": -32603, "message": "Remote failed to run move"}
    assert KEY not in audit.events[-1].error
    assert audit.events[-1].error == f"-32603: RuntimeError, ValueError {RAISED}"
    assert json.loads(audit.events[-1].arguments_repr)["connector"]["id"] == str(row.pk)


@pytest.mark.parametrize("method", ["resources/read", "tools/call"])
@pytest.mark.parametrize("change", ["disable", "delete", "hide"])
def test_a_connector_turned_off_removed_or_hidden_answers_nothing(
    wire: _Wire, change: str, method: str
) -> None:
    view, ann, row, _ = _setup()
    _approve_move(row)
    wire.methods.clear()
    ask = _ask if method == "resources/read" else _call
    assert "result" in ask(view, ann, row)
    if change == "disable":
        TenantConnector.objects.filter(pk=row.pk).update(enabled=False)
    elif change == "delete":
        TenantConnector.objects.filter(pk=row.pk).delete()
    else:
        TenantConnector.objects.filter(pk=row.pk).update(tenant=Tenant.objects.create(name="o"))
    assert ask(view, ann, row)["error"]["code"] == -32602
    assert wire.methods.count("server/discover") == 1


_UNAVAILABLE = {"code": -32602, "message": "This connector is not available to you now."}
_REFUSALS = ["disable", "delete", "hide", "unknown", "views off", "no connectors"]


def _refused(reason: str, method: str) -> tuple[Any, str, _Audit]:
    """The answer to a view of a connector the caller cannot reach, and the id it asked for."""
    view, ann, row, audit = _setup(views=reason != "views off")
    asked = f"connector-{row.pk + 1 if reason == 'unknown' else row.pk}"
    if reason == "disable":
        TenantConnector.objects.filter(pk=row.pk).update(enabled=False)
    elif reason == "delete":
        TenantConnector.objects.filter(pk=row.pk).delete()
    elif reason == "hide":
        TenantConnector.objects.filter(pk=row.pk).update(tenant=Tenant.objects.create(name="o"))
    elif reason == "no connectors":
        view = MCPAppsView(lambda: [], audit_logger=audit, csrf_exempt=True)
    params = {"uri": VIEW} if method == "resources/read" else {"name": "board", "arguments": {}}
    body = {"serverId": asked, "method": method, "params": params}
    answer = json.loads(async_to_sync(view)(request_as(ann, "post", body)).content)
    return answer, asked, audit


@pytest.mark.parametrize("method", ["resources/read", "tools/call"])
@pytest.mark.parametrize("reason", _REFUSALS)
def test_every_connector_the_caller_cannot_reach_gets_the_same_sentence(
    wire: _Wire, reason: str, method: str
) -> None:
    answer, _, _ = _refused(reason, method)
    assert answer == {"error": _UNAVAILABLE}


@pytest.mark.parametrize("method", ["resources/read", "tools/call"])
@pytest.mark.parametrize("reason", _REFUSALS)
def test_the_audit_record_of_an_unreachable_connector_keeps_the_id(
    wire: _Wire, reason: str, method: str
) -> None:
    _, asked, audit = _refused(reason, method)
    (event,) = audit.events
    assert event.error == f"-32602: The agent has no server '{asked}'"
    assert (event.tool_name, event.success) == (f"mcp_apps.{method}", False)
    shown = json.loads(event.arguments_repr)
    assert shown["serverId"] == asked
    assert "connector" not in shown


def test_a_server_of_the_mounts_own_that_is_unknown_is_still_named(wire: _Wire) -> None:
    view, ann, row, audit = _setup()
    error = _call(view, ann, row, server_id="nowhere")["error"]
    assert error == {"code": -32602, "message": "The agent has no server 'nowhere'"}
    assert audit.events[0].error == "-32602: The agent has no server 'nowhere'"


def test_an_unconnected_credential_names_the_connector(wire: _Wire) -> None:
    store = MemoryStore()
    view, ann, row, _ = _setup(store=store)
    store.held.clear()
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32001, "message": "Connect Remote to see this view"}
    assert wire.methods == []


class _ForgettingStore(MemoryStore):
    """Holds the credential for its first read only: one revoked between two reads."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    async def get(self, connector: Any, user: Any) -> Any:
        self.reads += 1
        held = await super().get(connector, user)
        self.held.clear()
        return held


def test_a_credential_gone_after_the_first_read_is_read_once_and_loads(wire: _Wire) -> None:
    store = _ForgettingStore()
    view, ann, row, _ = _setup(store=store)
    assert "result" in _ask(view, ann, row)
    assert store.reads == 1


def test_a_credential_revoked_before_the_load_answers_the_connect_notice(wire: _Wire) -> None:
    store = _ForgettingStore()
    view, ann, row, _ = _setup(store=store)
    store.held.clear()
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32001, "message": "Connect Remote to see this view"}
    assert (store.reads, wire.methods) == (1, [])


def test_a_shared_credential_connector_loads_with_no_member_credential(wire: _Wire) -> None:
    store = MemoryStore()
    view, ann, row, _ = _setup(store=store, shared_credential=True)
    store.held.clear()
    (item,) = _ask(view, ann, row)["result"]["contents"]
    assert item["text"] == HTML


def test_a_server_error_passes_through_coded(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    row.set_approved_tools([ApprovedTool("board", "h", view_uri=MISSING)])
    row.save()
    error = _ask(view, ann, row, uri=MISSING)["error"]
    assert error == {"code": -32602, "message": f"Unknown resource: '{MISSING}'"}


def test_a_url_the_policy_refuses_is_refused(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    TenantConnector.objects.filter(pk=row.pk).update(url="https://inside.example/mcp/")
    error = _ask(view, ann, row)["error"]
    assert (error["code"], "10.0.0.7" in error["message"]) == (-32602, True)


class _SlowPair(TokenPair):
    async def refresh(self, client: httpx2.AsyncClient) -> TokenPair:
        await asyncio.sleep(5)
        raise AssertionError("the view deadline did not bound the refresh")


def test_the_view_deadline_bounds_the_credential_refresh(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemoryStore()
    view, ann, row, audit = _setup(store=store)
    due = datetime(2000, 1, 1, tzinfo=UTC)
    store.held[(row.pk, ann.pk)] = _SlowPair(access_token="a", refresh_token="r", expires_at=due)
    limited = classmethod(lambda cls: ConnectorLimits(view_timeout=0.05))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32603, "message": "Remote did not answer within 0.05 seconds"}


def test_any_other_failure_names_the_connector_and_audits_no_message(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, ann, row, audit = _setup()

    async def broken(self: Any, uri: str) -> Any:
        raise_quoting_a_key()

    monkeypatch.setattr(ConnectorToolset, "read_view", broken)
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32603, "message": "Remote failed to load the view"}
    assert KEY not in audit.events[0].error
    assert audit.events[0].error == f"-32603: RuntimeError, ValueError {RAISED}"
    assert json.loads(audit.events[0].arguments_repr)["connector"]["id"] == str(row.pk)


@pytest.mark.parametrize("failure", ["store", "refresh"])
def test_a_credential_that_cannot_be_read_or_refreshed_asks_to_sign_in_again(
    wire: _Wire, failure: str
) -> None:
    store = BrokenStore()
    view, ann, row, audit = _setup(store=store)
    if failure == "store":
        store.broken.add(row.pk)
    else:
        due = datetime(2000, 1, 1, tzinfo=UTC)
        store.held[(row.pk, ann.pk)] = TokenPair(
            access_token="a", refresh_token="r", expires_at=due
        )
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32001, "message": "Sign in to Remote again to see this view"}
    assert audit.events[0].success is False
    assert KEY not in audit.events[0].error
    if failure == "store":
        assert audit.events[0].error == f"-32001: RuntimeError, ValueError {RAISED}"
    else:
        assert audit.events[0].error.startswith("-32001: NotImplementedError (raised at ")
    assert wire.methods == []


def test_the_view_asked_for_is_the_one_of_the_connector_named_not_another_visible_one(
    wire: _Wire,
) -> None:
    store = MemoryStore()
    view, ann, row, audit = _setup(store=store)
    other = connector(row.tenant, "Two", ann, url="https://two.example.com/mcp/")
    other.set_approved_tools([ApprovedTool("board", "h", view_uri=VIEW)])
    other.allowed_tools = ["board"]
    other.save()
    store.held[(other.pk, ann.pk)] = "token-two"
    assert "result" in _ask(view, ann, other)
    shown = json.loads(audit.events[0].arguments_repr)
    assert shown["connector"] == {"id": str(other.pk), "host": "two.example.com"}


def test_a_view_of_a_tool_the_connector_does_not_allow_is_refused(wire: _Wire) -> None:
    view, ann, row, _ = _setup(allowed_tools=[])
    error = _ask(view, ann, row)["error"]
    assert error["code"] == -32602
    assert "not the view of a tool this connector allows" in error["message"]


def _model(
    tool: str = "remote__board", args: str = '{"word": "hi"}', seen: list[Any] | None = None
) -> Any:
    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        last = messages[-1]
        if isinstance(last, ModelRequest) and any(
            isinstance(part, ToolReturnPart) for part in last.parts
        ):
            if seen is not None:
                seen.append(list(messages))
            yield "done"
            return
        yield {0: DeltaToolCall(name=tool, json_args=args, tool_call_id="c1")}

    return FunctionModel(stream_function=stream)


def _cdn(request: Any, found: Any) -> list[str]:
    return [f"https://cdn.{found.pk}.example"]


def _run(
    *,
    views: bool,
    monkeypatch: pytest.MonkeyPatch,
    wire: _Wire,
    domains: Any = _cdn,
    idle: bool = False,
    **mounted: Any,
) -> list[dict[str, Any]]:
    monkeypatch.setattr(server_module, "connector_http_client", wire.client)
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    row = connector(acme, "Remote", ann, url=URL, allowed_tools=["board"])
    row.always_allowed_tools = ["board"]
    listed = async_to_sync(list_server_tools)(row, "token")
    row.set_approved_tools([snapshot_tool(tool) for tool in listed])
    row.save()
    if idle:
        connector(acme, "Idle", ann, url="https://idle.example.com/mcp/")
    store = MemoryStore()
    store.held[(row.pk, ann.pk)] = "token"
    mount = ConnectorMount(
        TenantConnectorPolicy(), store, FakeFlow(), views=views, view_connect_domains=domains
    )
    mounted.setdefault("model", _model())
    view = DjangoAGUIView(ToolRegistry(), connectors=mount, csrf_exempt=False, **mounted)
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "show the board"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = RequestFactory().post("/agent/", data=body, content_type="application/json")
    request.user = ann

    async def drained() -> str:
        return await _drain(await view(request))

    frames = async_to_sync(drained)()
    return [json.loads(line[6:]) for line in frames.splitlines() if line.startswith("data: ")]


def test_the_view_activity_carries_the_tool_calls_connector_and_its_domains_on_the_wire(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    frames = _run(views=True, monkeypatch=monkeypatch, wire=wire)
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    activity = next(frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT")
    content = activity["content"]
    assert content["serverId"] == f"connector-{start['metadata']['connector']['id']}"
    called = dict(start["metadata"]["connector"])
    assert called.pop("canAlwaysAllow") is True
    assert content["connector"] == called
    assert set(content["connector"]) == {"id", "name", "host", "editable", "sharedCredential"}
    assert content["connectDomains"] == [f"https://cdn.{content['connector']['id']}.example"]


def test_the_domains_are_asked_once_and_only_for_a_connector_that_offered_tools(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    asked: list[str] = []

    def domains(request: Any, found: Any) -> list[str]:
        """The query raises SynchronousOnlyOperation if this runs on the event loop."""
        asked.append(f"{found.name} of {Tenant.objects.get().name}")
        return []

    _run(views=True, monkeypatch=monkeypatch, wire=wire, domains=domains, idle=True)
    assert asked == ["Remote of acme"]


def test_a_domains_callable_that_raises_leaves_the_connector_with_none_and_the_run_going(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire, caplog: Any
) -> None:
    def domains(request: Any, found: Any) -> list[str]:
        raise_quoting_a_key()

    frames = _run(views=True, monkeypatch=monkeypatch, wire=wire, domains=domains)
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    activity = next(frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT")
    assert start["metadata"]["connector"]["name"] == "Remote"
    assert activity["content"]["connectDomains"] == []
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert KEY not in caplog.text
    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == [
        f"The view domains of connector {start['metadata']['connector']['id']} could not be read: "
        f"RuntimeError, ValueError {RAISED}."
    ]


def test_with_views_off_the_view_activity_is_not_stamped(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    frames = _run(views=False, monkeypatch=monkeypatch, wire=wire)
    activity = next(frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT")
    assert activity["content"]["resourceUri"] == VIEW
    assert not {"connector", "connectDomains"} & set(activity["content"])


def _stored_view(store: Any) -> dict[str, Any]:
    (conversation,) = store.saved
    (activity,) = [m for m in conversation.messages if m["role"] == "activity"]
    return activity


def _streamed_view(frames: list[dict[str, Any]]) -> dict[str, Any]:
    frame = next(frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT")
    return {
        "id": frame["messageId"],
        "role": "activity",
        "activityType": "mcp-apps",
        "content": frame["content"],
    }


def test_a_stored_connector_view_keeps_the_stamp_and_the_id_it_streamed(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    store = _Store()
    frames = _run(views=True, monkeypatch=monkeypatch, wire=wire, conversation_store=store)
    stored = _stored_view(store)
    assert stored["content"]["connector"]["name"] == "Remote"
    assert stored["content"]["connectDomains"] == [
        f"https://cdn.{stored['content']['connector']['id']}.example"
    ]
    assert stored == _streamed_view(frames)


def test_a_resumed_run_keeps_the_stamp_and_the_id_of_a_view_stored_before_it(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    store, seen = _Store(), []
    model = _model(seen=seen)
    _run(views=True, monkeypatch=monkeypatch, wire=wire, conversation_store=store, model=model)
    turn = {"id": "u2", "role": "user", "content": "and now?"}
    payload = {"threadId": "t1", "runId": "r2", "messages": [turn], "tools": [], "context": []}
    resumed = _Store()
    session = AgentSession(
        Agent(TestModel()),
        AGUIAdapter.build_run_input(json.dumps(payload).encode()),
        RequestFactory().post("/agent/"),
        deps=AgentDeps(user=None),
        audit_logger=NullAuditLogger(),
        config=build_ag_ui_config(),
        conversation_store=resumed,
        message_history=seen[-1],
        source_messages=messages_from_jsonable(store.saved[0].messages),
    )

    async def drained() -> None:
        async for _ in session.stream():
            ...

    async_to_sync(drained)()
    assert "connector" in _stored_view(store)["content"]
    assert _stored_view(resumed) == _stored_view(store)


def _both_views() -> Any:
    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        if len(messages) > 1:
            yield "done"
            return
        yield {
            0: DeltaToolCall(name="remote__board", json_args='{"word": "hi"}', tool_call_id="c0"),
            1: DeltaToolCall(name="model_bump", json_args='{"n": 1}', tool_call_id="c1"),
        }

    return FunctionModel(stream_function=stream)


def test_a_connector_view_that_streams_after_a_later_calls_view_is_stored_as_it_streamed(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    store = _Store()
    frames = _run(
        views=True,
        monkeypatch=monkeypatch,
        wire=wire,
        conversation_store=store,
        mcp_server=_apps_server(),
        model=_both_views(),
    )
    streamed = {
        frame["messageId"]: frame["content"]
        for frame in frames
        if frame["type"] == "ACTIVITY_SNAPSHOT"
    }
    (conversation,) = store.saved
    stored = {m["id"]: m["content"] for m in conversation.messages if m["role"] == "activity"}
    assert [content["serverId"] for content in streamed.values()][0] == "mcp"
    assert sorted("connector" in content for content in stored.values()) == [False, True]
    assert stored == streamed


def test_with_views_off_the_stored_view_has_no_stamp(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    store = _Store()
    frames = _run(views=False, monkeypatch=monkeypatch, wire=wire, conversation_store=store)
    stored = _stored_view(store)
    assert not {"connector", "connectDomains"} & set(stored["content"])
    assert stored == _streamed_view(frames)


def test_a_first_party_view_is_stored_unstamped_beside_a_views_mount(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    store = _Store()
    frames = _run(
        views=True,
        monkeypatch=monkeypatch,
        wire=wire,
        conversation_store=store,
        mcp_server=_apps_server(),
        model=_model("model_bump", '{"n": 1}'),
    )
    stored = _stored_view(store)
    assert stored["content"]["serverId"] == "mcp"
    assert not {"connector", "connectDomains"} & set(stored["content"])
    assert stored == _streamed_view(frames)


def test_a_uri_that_is_not_a_string_is_invalid(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    body = {"serverId": f"connector-{row.pk}", "method": "resources/read", "params": {"uri": 1}}
    answer = json.loads(async_to_sync(view)(request_as(ann, "post", body)).content)
    assert answer["error"] == {"code": -32602, "message": "params.uri must be a string"}
    assert wire.methods == []


def test_listing_a_servers_tools_closes_the_client_it_connected_with(wire: _Wire) -> None:
    _, _, row, _ = _setup()
    tools = async_to_sync(list_server_tools)(row, "token")
    assert [tool.name for tool in tools] == ["board", "move"]
    assert wire.used == {0}
    assert [client.is_closed for client in wire.clients] == [True]


def test_a_run_and_its_setup_close_every_client_they_connected_with(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire
) -> None:
    frames = _run(views=True, monkeypatch=monkeypatch, wire=wire)
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert "tools/call" in wire.methods
    assert len(wire.used) == 2
    assert [wire.clients[index].is_closed for index in sorted(wire.used)] == [True, True]


def test_an_app_only_tool_tested_and_saved_in_the_editor_is_callable_from_its_view(
    wire: _Wire,
) -> None:
    store = MemoryStore()
    view, ann, row, _ = _setup(store=store)
    row.set_approved_tools([])
    row.save()
    mount = ConnectorMount(TenantConnectorPolicy(), store, FakeFlow(), views=True)
    editor = ConnectorEditorView(mount, csrf_exempt=True)
    tested = async_to_sync(editor)(request_as(ann, "post", {}), str(row.pk), "test")
    (app,) = json.loads(tested.content)["appTools"]
    assert app["name"] == "move"
    reviewed = {k: app[k] for k in ("name", "schemaHash", "viewUri")}
    tool = {**reviewed, "allowed": True, "alwaysAllowed": False, "appOnly": True}
    body = {"name": "Remote", "tools": [tool]}
    assert async_to_sync(editor)(request_as(ann, "put", body), str(row.pk)).status_code == 200
    assert _call(view, ann, row)["result"]["structuredContent"] == {"moved": "c1"}


def test_a_slow_tool_is_refused_and_audited_by_the_toolset_not_cut_off_by_the_route(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, ann, row, audit = _setup()
    _approve_move(row)

    async def slow(self: Any, name: str, arguments: Any) -> Any:
        move_the_clock_on(monkeypatch, 60)
        await asyncio.sleep(30)

    monkeypatch.setattr(LeafServer, "call_tool_for_app", slow, raising=False)
    # The limit bounds the connect too, so it is ample, and the slow tool spends it at once.
    limited = classmethod(lambda cls: ConnectorLimits(call_timeout=60))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)
    error = _call(view, ann, row)["error"]
    assert error["code"] == -32602
    assert "second deadline" in error["message"]
    (called,) = [event for event in audit.events if event.started_by == "view"]
    assert called.success is False


def test_a_call_that_finished_is_not_held_by_a_server_slow_to_close(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    view, ann, row, _ = _setup()
    _approve_move(row)
    closing = LeafServer.__aexit__

    async def slow_exit(self: Any, *exc: Any) -> Any:
        if self._running_count == 1:
            move_the_clock_on(monkeypatch, 60)
            await asyncio.sleep(30)
        return await closing(self, *exc)

    monkeypatch.setattr(LeafServer, "__aexit__", slow_exit)
    # One limit bounds connect, call and close: ample for all three, and the close spends it.
    limited = classmethod(lambda cls: ConnectorLimits(call_timeout=60))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)
    started = time.monotonic()
    answer = _call(view, ann, row)
    assert answer["result"]["structuredContent"] == {"moved": "c1"}
    assert time.monotonic() - started < 10
    assert "timed out" in caplog.text


_WHY = "Your plan no longer includes this connector."


class _Reasoned(TenantConnectorPolicy):
    """Gives `why` for every connector, once set; it reads the database, so not on the loop."""

    why: str | None = None

    def unavailable_reason(self, request: Any, connector: Any) -> str | None:
        Tenant.objects.get(pk=connector.tenant_id)
        return self.why


@pytest.mark.parametrize("signed_in", [True, False])
@pytest.mark.parametrize("method", ["resources/read", "tools/call"])
def test_a_connector_with_a_reason_answers_the_plain_sentence_and_is_sent_nothing(
    wire: _Wire, method: str, signed_in: bool
) -> None:
    policy = _Reasoned()
    store = MemoryStore()
    view, ann, row, audit = _setup(policy=policy, store=store)
    if not signed_in:
        store.held.clear()
    policy.why = _WHY
    answer = _ask(view, ann, row, method=method)
    sentence = "This connector cannot be used right now."
    assert answer["error"] == {"code": -32602, "message": sentence}
    assert _WHY not in json.dumps(answer)
    assert _WHY not in f"{audit.events[0].error} {audit.events[0].arguments_repr}"
    assert wire.methods == []


def test_a_view_of_a_connector_the_policy_gives_no_reason_for_loads(wire: _Wire) -> None:
    view, ann, row, _ = _setup(policy=_Reasoned())
    assert "result" in _ask(view, ann, row)
