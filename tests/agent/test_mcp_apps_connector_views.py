from __future__ import annotations

import asyncio
import importlib
import json
from datetime import UTC, datetime
from typing import Any

import django_spec_agents.connectors as connectors_module
import httpx2
import pytest
from asgiref.sync import async_to_sync
from django.core.handlers.asgi import ASGIHandler
from django.urls import clear_url_caches, path
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorLimits,
    ConnectorToolset,
    TokenPair,
    snapshot_tool,
)
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta

from django_ag_ui.agent.mcp_apps_view import MCPAppsView
from django_ag_ui.connectors import ConnectorMount
from django_ag_ui.connectors import utils as ag_ui_utils
from tests.agent.test_mcp_apps_route import _apps_server
from tests.agent.test_stored_ids_match_the_stream import _Store
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import BrokenStore, FakeFlow, MemoryStore, connector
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


def _setup(*, views: bool = True, store: MemoryStore | None = None, **fields: Any) -> Any:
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
    mount = ConnectorMount(TenantConnectorPolicy(), store, FakeFlow(), views=views)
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


def test_tools_call_on_a_connector_is_refused(wire: _Wire) -> None:
    view, ann, row, _ = _setup()
    assert _ask(view, ann, row, method="tools/call")["error"]["code"] == -32601
    assert wire.methods == []


@pytest.mark.parametrize("change", ["disable", "delete", "hide"])
def test_a_connector_turned_off_removed_or_hidden_answers_nothing(wire: _Wire, change: str) -> None:
    view, ann, row, _ = _setup()
    assert "result" in _ask(view, ann, row)
    if change == "disable":
        TenantConnector.objects.filter(pk=row.pk).update(enabled=False)
    elif change == "delete":
        TenantConnector.objects.filter(pk=row.pk).delete()
    else:
        TenantConnector.objects.filter(pk=row.pk).update(tenant=Tenant.objects.create(name="o"))
    assert _ask(view, ann, row)["error"]["code"] == -32602
    assert wire.methods.count("server/discover") == 1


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


def test_any_other_failure_names_the_connector_and_keeps_the_detail_in_the_audit(
    wire: _Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    view, ann, row, audit = _setup()

    async def broken(self: Any, uri: str) -> Any:
        raise RuntimeError("client failed")

    monkeypatch.setattr(ConnectorToolset, "read_view", broken)
    error = _ask(view, ann, row)["error"]
    assert error == {"code": -32603, "message": "Remote failed to load the view"}
    assert "client failed" in audit.events[0].error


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
    from pydantic_ai.messages import ModelRequest, ToolReturnPart
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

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
    from django.test import RequestFactory
    from django_spec_agents.registry.tool_registry import ToolRegistry

    from django_ag_ui.agent.agui_view import DjangoAGUIView
    from django_ag_ui.connectors.utils import list_server_tools
    from tests.agent.test_agui_view import _drain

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
    assert content["connector"] == start["metadata"]["connector"]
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
        raise RuntimeError("policy broke")

    frames = _run(views=True, monkeypatch=monkeypatch, wire=wire, domains=domains)
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    activity = next(frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT")
    assert start["metadata"]["connector"]["name"] == "Remote"
    assert activity["content"]["connectDomains"] == []
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == [
        f"The view domains of connector {start['metadata']['connector']['id']} could not be read."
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
    from django.test import RequestFactory
    from django_spec_agents.agent.types.agent_deps import AgentDeps
    from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
    from pydantic_ai import Agent
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.ui.ag_ui import AGUIAdapter

    from django_ag_ui.agent.agent_session import AgentSession
    from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
    from django_ag_ui.persistence.utils import messages_from_jsonable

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
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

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
    from django_ag_ui.connectors.utils import list_server_tools

    _, _, row, _ = _setup()
    tools = async_to_sync(list_server_tools)(row, "token")
    assert [tool.name for tool in tools] == ["board"]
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
