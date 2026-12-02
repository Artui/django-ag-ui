from __future__ import annotations

import asyncio
import json
from typing import Any, cast
from urllib.parse import urlsplit

from django.db import transaction
from django.http import HttpRequest
from django_spec_agents.connectors import (
    AbstractConnector,
    Credential,
    connector_http_client,
)
from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.usage import RunUsage

from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.connectors.connectors_changed import connectors_changed


class ConnectorRequestError(Exception):
    """A write the editor refuses with ``status``, naming the wire ``field`` that broke a rule."""

    def __init__(self, message: str, *, status: int = 400, field: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.field = field

    def body(self) -> dict[str, str]:
        body = {"error": str(self)}
        return body if self.field is None else {**body, "field": self.field}


def json_object(request: HttpRequest) -> dict[str, Any]:
    """The request's JSON object body, or a ``400``."""
    try:
        body = json.loads(request.body)
    except (ValueError, TypeError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise ConnectorRequestError("The request body must be a JSON object.")
    return body


def find(rows: list[Any], connector_id: str) -> Any:
    """The row whose primary key is ``connector_id``, or a ``404``."""
    found = next((row for row in rows if str(row.pk) == connector_id), None)
    if found is None:
        raise ConnectorRequestError("not found", status=404)
    return found


def editor_entry(connector: Any, *, authorized: bool) -> dict[str, Any]:
    """A connector as the editor serves it; the credential itself never leaves the store."""
    return {
        "id": str(connector.pk),
        "name": connector.name,
        "url": connector.url,
        "host": urlsplit(connector.url).hostname or "",
        "enabled": connector.enabled,
        "sharedCredential": connector.shared_credential,
        "authorized": authorized,
        "allowedTools": sorted(connector.get_allowed_tools()),
        "approvedTools": [
            {"name": tool.name, "schemaHash": tool.schema_hash}
            for tool in connector.get_approved_tools()
        ],
        "alwaysAllowedTools": sorted(connector.get_always_allowed_tools()),
    }


def available_entry(connector: Any, *, editable: bool, authorized: bool) -> dict[str, Any]:
    """A row of ``connectors/available/``: a read-only one carries no URL, which can hold a key."""
    if editable:
        return {**editor_entry(connector, authorized=authorized), "editable": True}
    approved = {tool.name for tool in connector.get_approved_tools()}
    return {
        "id": str(connector.pk),
        "name": connector.name,
        "host": urlsplit(connector.url).hostname or "",
        "enabled": connector.enabled,
        "editable": False,
        "sharedCredential": connector.shared_credential,
        "authorized": authorized,
        "tools": sorted(approved & set(connector.get_allowed_tools())),
    }


def server_toolset(connector: Any, credential: Credential | None) -> AbstractToolset[Any]:
    # Optional dependency: `pydantic_ai.mcp` needs fastmcp, which only the extra installs.
    from pydantic_ai.mcp import MCPToolset

    return MCPToolset(
        connector.url,
        auth=credential,
        http_client=connector_http_client(type(connector).url_policy()),
        include_instructions=False,
    )


async def list_server_tools(connector: Any, credential: Credential | None) -> list[ToolDefinition]:
    """Every tool the server offers a model now, within the connector's call deadline."""
    toolset = server_toolset(connector, credential)
    ctx = cast("RunContext[Any]", RunContext(deps=None, model=cast("Any", None), usage=RunUsage()))
    async with asyncio.timeout(type(connector).connector_limits().call_timeout):
        async with toolset:
            tools = await toolset.get_tools(ctx)
    return [tool.tool_def for tool in tools.values()]


def announce_connector_changed(sender: Any, instance: Any, **kwargs: Any) -> None:
    """Queue a connectors-changed event on the run streaming in this context, once committed."""
    sink = INVALIDATION_SINK.get()
    if sink is None or not isinstance(instance, AbstractConnector):
        return
    event = connectors_changed(str(instance.pk), instance.name)
    transaction.on_commit(lambda: sink.append(event))
