from __future__ import annotations

import importlib
import json
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui import AGUIServer
from django_ag_ui.connectors import CONNECTORS_NEED_CONNECT_EVENT_NAME, ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import BrokenStore, FakeFlow, MemoryStore, connector
from tests.persistence.test_thread_status import _route
from tests.skillapp.models import Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)


async def _answer(messages: list[Any], info: AgentInfo) -> Any:
    yield "Done."


def _server(store: Any = None, *, mounted: bool = True) -> AGUIServer:
    mount = ConnectorMount(TenantConnectorPolicy(), store or MemoryStore(), FakeFlow())
    return AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=_answer),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        connectors=mount if mounted else None,
    )


async def _run(server: AGUIServer, user: Any) -> list[dict[str, Any]]:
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
    response = await server._view(request)
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    lines = "".join(chunks).splitlines()
    return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


def _announced(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        frame
        for frame in frames
        if frame["type"] == "CUSTOM" and frame["name"] == CONNECTORS_NEED_CONNECT_EVENT_NAME
    ]


async def _member_with_linear() -> tuple[Any, Any]:
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    linear = await sync_to_async(connector)(acme, "Linear", ann, url="https://linear.example/mcp")
    return ann, linear


async def test_an_unconnected_connector_is_announced_once_before_the_run_ends() -> None:
    ann, linear = await _member_with_linear()
    frames = await _run(_server(), ann)
    announced = _announced(frames)
    named = {
        "id": str(linear.pk),
        "name": "Linear",
        "host": "linear.example",
        "editable": True,
        "sharedCredential": False,
    }
    assert [frame["value"] for frame in announced] == [{"connectors": [named]}]
    types = [frame["type"] for frame in frames]
    assert types[0] == "RUN_STARTED"
    assert frames.index(announced[0]) < types.index("RUN_FINISHED")


async def test_an_unreachable_connector_is_not_announced() -> None:
    ann, linear = await _member_with_linear()
    frames = await _run(_server(BrokenStore(linear)), ann)
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _announced(frames) == []


async def test_a_mount_without_connectors_announces_nothing() -> None:
    ann, _linear = await _member_with_linear()
    frames = await _run(_server(mounted=False), ann)
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _announced(frames) == []


async def test_a_stored_thread_read_back_carries_no_announcement() -> None:
    ann, _linear = await _member_with_linear()
    server = _server()
    assert _announced(await _run(server, ann))
    request = AsyncRequestFactory().get("/agent/threads/t1/")
    request.user = ann
    response = await _route(server, "thread")(request, thread_id="t1")
    assert response.status_code == 200
    assert "Done." in response.content.decode()
    assert CONNECTORS_NEED_CONNECT_EVENT_NAME not in response.content.decode()


class _Refused(FunctionToolset[Any]):
    async def __aenter__(self) -> Any:
        raise ConnectionRefusedError("refused")


async def test_a_shared_connector_whose_keyless_connection_failed_is_announced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = importlib.import_module("django_spec_agents.connectors.connector_toolsets")
    monkeypatch.setattr(
        module, "server_toolset_and_client", lambda _connector, _credential: (_Refused(), None)
    )
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    shared = await sync_to_async(connector)(acme, "Shared", shared_credential=True)
    announced = _announced(await _run(_server(), ann))
    entry = announced[0]["value"]["connectors"][0]
    assert (entry["id"], entry["sharedCredential"], entry["editable"]) == (
        str(shared.pk),
        True,
        False,
    )
