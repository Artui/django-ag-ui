from __future__ import annotations

from typing import Any

import anyio
import httpx2
import pytest
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.connectors import utils
from tests.connectorapp.models import TenantConnector


def _lookup(query: str) -> str:
    """Look a thing up."""
    return query


async def test_listing_returns_the_tools_a_model_would_see(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def server(connector: Any, credential: Any, *, http_client: Any) -> FunctionToolset[Any]:
        seen.append(credential)
        return FunctionToolset([_lookup])

    monkeypatch.setattr(utils, "connector_server_toolset", server)
    row = TenantConnector(name="Linear", url="https://linear.example/mcp")
    tools = await utils.list_server_tools(row, "token")
    assert [tool.name for tool in tools] == ["_lookup"]
    assert seen == ["token"]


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
