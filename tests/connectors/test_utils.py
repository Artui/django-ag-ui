from __future__ import annotations

from typing import Any

import anyio
import httpx2
import pytest
from mcp.types import Tool
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.connectors import utils
from tests.connectorapp.models import TenantConnector


class _Listed:
    async def __aenter__(self) -> _Listed:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def list_tools(self) -> list[Tool]:
        schema = {"type": "object"}
        return [
            Tool(name="app", inputSchema=schema, _meta={"ui": {"visibility": ["app"]}}),
            Tool(name="lookup", inputSchema=schema),
            Tool(name="nobody", inputSchema=schema, _meta={"ui": {"visibility": []}}),
        ]


async def test_listing_returns_the_model_tools_then_the_app_only_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    def server(connector: Any, credential: Any, *, http_client: Any) -> _Listed:
        seen.append(credential)
        return _Listed()

    monkeypatch.setattr(utils, "connector_server_toolset", server)
    row = TenantConnector(name="Linear", url="https://linear.example/mcp")
    tools = await utils.list_server_tools(row, "token")
    assert [tool.name for tool in tools] == ["lookup", "app"]
    assert seen == ["token"]


@pytest.mark.parametrize(
    ("body", "waits"),
    [
        (b'{"jsonrpc": "2.0", "id": 0, "method": "tools/list"}', True),
        (b'{"jsonrpc": "2.0", "method": "notifications/cancelled"}', False),
        (b'{"jsonrpc": "2.0", "id": 0, "result": {}}', False),
        (b"7", False),
        (b"grant_type=refresh_token", False),
        (b"", False),
    ],
    ids=["call", "notification", "reply", "number", "form", "empty"],
)
def test_only_a_call_waits_for_an_answer(body: bytes, waits: bool) -> None:
    assert utils._is_call(body) is waits


class _SlowClose(httpx2.AsyncBaseTransport):
    def __init__(self) -> None:
        self.closed = False

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise AssertionError

    async def aclose(self) -> None:
        await anyio.lowlevel.checkpoint()
        self.closed = True


class _CancelsOnEntry(FunctionToolset[Any]):
    def __init__(self, scope: anyio.CancelScope) -> None:
        super().__init__()
        self.scope = scope

    async def __aenter__(self) -> Any:
        self.scope.cancel()
        await anyio.lowlevel.checkpoint()
        raise AssertionError


async def test_a_cancelled_listing_lets_its_transport_finish_closing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = _SlowClose()
    reached = False
    with anyio.CancelScope() as scope:
        monkeypatch.setattr(
            utils, "connector_http_client", lambda policy: httpx2.AsyncClient(transport=transport)
        )
        monkeypatch.setattr(
            utils, "connector_server_toolset", lambda *a, **k: _CancelsOnEntry(scope)
        )
        row = TenantConnector(name="Linear", url="https://linear.example/mcp")
        await utils.list_server_tools(row, "token")
        reached = True
    assert scope.cancelled_caught
    assert not reached
    assert transport.closed
