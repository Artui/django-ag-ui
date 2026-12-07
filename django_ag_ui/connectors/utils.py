from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
from django.db import transaction
from django.http import HttpRequest
from django_spec_agents.connectors import (
    AbstractConnector,
    connector_http_client,
    connector_server_toolset,
    list_connector_tools,
)
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.connectors.connectors_changed import connectors_changed


class ConnectorRequestError(Exception):
    """A refusal with HTTP ``status``, the wire ``field`` that broke a rule, and a wire ``kind``."""

    def __init__(
        self, message: str, *, status: int = 400, field: str | None = None, kind: str | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.field = field
        self.kind = kind

    def body(self) -> dict[str, str]:
        body = {"error": str(self)}
        if self.field is not None:
            body["field"] = self.field
        if self.kind is not None:
            body["status"] = self.kind
        return body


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
            {"name": tool.name, "schemaHash": tool.schema_hash, "appOnly": tool.app_only}
            for tool in connector.get_approved_tools()
        ],
        "alwaysAllowedTools": sorted(connector.get_always_allowed_tools()),
    }


def available_entry(connector: Any, *, editable: bool, authorized: bool) -> dict[str, Any]:
    """A row of ``connectors/available/``: a read-only one carries no URL, which can hold a key."""
    if editable:
        return {**editor_entry(connector, authorized=authorized), "editable": True}
    allowed = set(connector.get_allowed_tools())
    held = [tool for tool in connector.get_approved_tools() if tool.name in allowed]
    return {
        "id": str(connector.pk),
        "name": connector.name,
        "host": urlsplit(connector.url).hostname or "",
        "enabled": connector.enabled,
        "editable": False,
        "sharedCredential": connector.shared_credential,
        "authorized": authorized,
        "tools": sorted(tool.name for tool in held if not tool.app_only),
        "appTools": sorted(tool.name for tool in held if tool.app_only),
    }


async def list_server_tools(
    connector: Any, credential: httpx2.Auth | str | None
) -> list[ToolDefinition]:
    """The server's model tools, then its app-only ones, within the call deadline, client closed."""
    client = connector_http_client(type(connector).url_policy())
    try:
        toolset = connector_server_toolset(connector, credential, http_client=client)
        async with asyncio.timeout(type(connector).connector_limits().call_timeout):
            async with toolset:
                model, app_only = await list_connector_tools(toolset)
    finally:
        with anyio.CancelScope(shield=True):
            await client.aclose()
    return [*model, *app_only]


def announce_connector_changed(sender: Any, instance: Any, **kwargs: Any) -> None:
    """Queue a connectors-changed event on the run streaming in this context, once committed."""
    sink = INVALIDATION_SINK.get()
    if sink is None or not isinstance(instance, AbstractConnector):
        return
    event = connectors_changed(str(instance.pk), instance.name)
    transaction.on_commit(lambda: sink.append(event))
