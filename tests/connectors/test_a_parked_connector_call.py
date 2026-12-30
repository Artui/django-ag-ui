from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.waiting_connector import WaitingConnector
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import tool
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.connectors import CONNECTOR_FIELD, ConnectorMount
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_call_always_allow import _Broken, _Policy, _resolver
from tests.connectors.test_connector_runs import _frames
from tests.skillapp.models import Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)


def _model(*names: str) -> FunctionModel:
    """Calls every one of ``names`` in one response, then answers."""

    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        yield {
            at: DeltaToolCall(name=name, json_args='{"query": "q"}', tool_call_id=f"c{at}")
            for at, name in enumerate(names)
        }

    return FunctionModel(stream_function=stream)


async def _server(
    monkeypatch: pytest.MonkeyPatch,
    policy: Any,
    *calls: str,
    team: bool = False,
    **connector_fields: Any,
) -> tuple[AGUIServer, Any]:
    """A server with one connector, and the caller it runs for."""
    monkeypatch.setattr(
        "django_ag_ui.connectors.run_connectors.connector_toolsets", _resolver(frozenset())
    )
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    await sync_to_async(connector)(acme, "Linear", None if team else ann, **connector_fields)
    registry = ToolRegistry()

    @tool(registry, destructive=True)
    def delete_thing(query: str) -> str:
        """Delete a thing."""
        return f"deleted {query}"

    server = AGUIServer(
        registry,
        id="helper",
        model=_model(*calls),
        connectors=ConnectorMount(policy, MemoryStore(), FakeFlow()),
        conversation_store=DefaultConversationStore(),
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, tool_guard=ToolGuardConfig(enabled=True)),
        csrf_exempt=True,
    )
    return server, ann


def _view(server: AGUIServer, name: str) -> Any:
    patterns, _, _ = server.urls
    return next(p for p in patterns if p.name == name).callback


async def _listed(server: AGUIServer, user: Any) -> dict[str, dict[str, Any]]:
    """The interrupts of the caller's one thread, as the thread list serves them, by call."""
    request = AsyncRequestFactory().get("/agent/threads/")
    request.user = user
    response = await _view(server, "threads")(request)
    [row] = json.loads(response.content)["threads"]
    return {interrupt["toolCallId"]: interrupt for interrupt in row["interrupts"]}


def _ended_on(frames: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The interrupts the stream ended on, by call."""
    finished = next(frame for frame in frames if frame["type"] == "RUN_FINISHED")
    return {interrupt["toolCallId"]: interrupt for interrupt in finished["outcome"]["interrupts"]}


async def _posted(server: AGUIServer, user: Any) -> dict[str, dict[str, Any]]:
    """Run through the view, as a page does."""
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "look it up"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = AsyncRequestFactory().post("/agent/", data=body, content_type="application/json")
    request.user = user
    return _ended_on(_frames(await _drain(await _view(server, "endpoint")(request))))


async def _fired(server: AGUIServer, user: Any) -> dict[str, dict[str, Any]]:
    """Run headless, as a routine's firing does, and read what its stream logged."""
    stop = await AGUIHeadlessRunner(server).run_to_first_stop("helper", "go", user, timeout=5)
    logged = await DefaultRunStore().read(stop.run_id, request=server.headless_request(user))
    return _ended_on([entry.event for entry in logged])


@pytest.mark.parametrize("ran", [_posted, _fired], ids=["through-the-view", "headless"])
@pytest.mark.parametrize(
    ("policy", "fields", "told"),
    [
        (_Policy(), {}, {"editable": True, "canAlwaysAllow": True, "sharedCredential": False}),
        (
            _Policy(),
            {"team": True, "shared_credential": True},
            {"editable": False, "canAlwaysAllow": False, "sharedCredential": True},
        ),
        (_Broken(), {}, {"editable": True, "sharedCredential": False}),
    ],
    ids=["may-always-allow", "shared-team-connector", "policy-raises"],
)
async def test_the_thread_list_names_the_connector_as_the_live_stream_did(
    monkeypatch: pytest.MonkeyPatch,
    ran: Any,
    policy: TenantConnectorPolicy,
    fields: dict[str, Any],
    told: dict[str, bool],
) -> None:
    server, ann = await _server(monkeypatch, policy, "linear___search", **fields)

    live = (await ran(server, ann))["c0"]["metadata"][CONNECTOR_FIELD]
    listed = (await _listed(server, ann))["c0"]["metadata"]

    assert listed.get(CONNECTOR_FIELD) == live
    assert (live["name"], live["host"]) == ("Linear", "linear.example")
    assert {key: live[key] for key in live if key not in ("id", "name", "host")} == told

    await TenantConnector.objects.aupdate(name="Renamed")
    assert (await _listed(server, ann))["c0"]["metadata"][CONNECTOR_FIELD] == live


@pytest.mark.parametrize("ran", [_posted, _fired], ids=["through-the-view", "headless"])
async def test_of_several_parked_calls_only_the_connectors_one_names_it(
    monkeypatch: pytest.MonkeyPatch, ran: Any
) -> None:
    server, ann = await _server(monkeypatch, _Policy(), "delete_thing", "linear___search")

    live = await ran(server, ann)
    listed = await _listed(server, ann)

    assert CONNECTOR_FIELD not in live["c0"].get("metadata", {})
    assert set(listed["c0"]["metadata"]) == {"destructive", "kind"}
    assert listed["c1"]["metadata"].get(CONNECTOR_FIELD) == live["c1"]["metadata"][CONNECTOR_FIELD]


async def test_the_run_store_keeps_the_connector_as_its_own_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, ann = await _server(monkeypatch, _Broken(), "linear___search")

    stop = await AGUIHeadlessRunner(server).run_to_first_stop("helper", "go", ann, timeout=5)

    request = server.headless_request(ann)
    state = await DefaultRunStore().get(stop.thread_id, request=request)
    [waiting] = state.waiting
    assert isinstance(waiting.connector, WaitingConnector)
    assert waiting.connector.can_always_allow is None
