from __future__ import annotations

from typing import Any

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
