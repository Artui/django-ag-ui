from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.connectors import connector_http_client
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.connectors import utils
from tests.connectorapp.models import FakeDnsPolicy, TenantConnector


def _lookup(query: str) -> str:
    """Look a thing up."""
    return query


def test_the_server_toolset_reaches_the_server_through_the_url_policys_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policies: list[Any] = []

    def client(policy: Any) -> Any:
        policies.append(policy)
        return connector_http_client(policy)

    monkeypatch.setattr(utils, "connector_http_client", client)
    row = TenantConnector(name="Linear", url="https://linear.example/mcp")
    toolset = utils.server_toolset(row, "token")
    assert isinstance(toolset, MCPToolset)
    assert toolset.include_instructions is False
    assert [type(policy) for policy in policies] == [FakeDnsPolicy]


async def test_listing_returns_the_tools_a_model_would_see(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def server(connector: Any, credential: Any) -> FunctionToolset[Any]:
        seen.append(credential)
        return FunctionToolset([_lookup])

    monkeypatch.setattr(utils, "server_toolset", server)
    row = TenantConnector(name="Linear", url="https://linear.example/mcp")
    tools = await utils.list_server_tools(row, "token")
    assert [tool.name for tool in tools] == ["_lookup"]
    assert seen == ["token"]
