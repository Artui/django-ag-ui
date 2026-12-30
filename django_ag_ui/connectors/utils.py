from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
from django.http import HttpRequest
from django_spec_agents.connectors import (
    CredentialHolder,
    connector_http_client,
    connector_server_toolset,
    connector_unavailable_reason,
    list_connector_tools,
)
from pydantic_ai.tools import ToolDefinition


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


def credential_is_shared(connector: Any) -> bool:
    """`credential_holder()`, not `shared_credential`: a host may override the method."""
    return connector.credential_holder() is CredentialHolder.SHARED


def refuse_if_unavailable(policy: Any, request: HttpRequest, connector: Any) -> None:
    """A `409` with the policy's reason; ask only about a row the caller was already admitted to."""
    reason = connector_unavailable_reason(policy, request, connector)
    if reason is not None:
        raise ConnectorRequestError(reason, status=409)


def editor_entry(
    connector: Any, *, authorized: bool, unavailable_reason: str | None
) -> dict[str, Any]:
    """A connector as the editor serves it; the credential itself never leaves the store."""
    entry = {
        "id": str(connector.pk),
        "name": connector.name,
        "url": connector.url,
        "host": urlsplit(connector.url).hostname or "",
        "enabled": connector.enabled,
        "sharedCredential": credential_is_shared(connector),
        "authorized": authorized,
        "allowedTools": sorted(connector.get_allowed_tools()),
        "approvedTools": [
            {"name": tool.name, "schemaHash": tool.schema_hash, "appOnly": tool.app_only}
            for tool in connector.get_approved_tools()
        ],
        "alwaysAllowedTools": sorted(connector.get_always_allowed_tools()),
    }
    return _with_reason(entry, unavailable_reason)


def available_entry(
    connector: Any, *, editable: bool, authorized: bool, unavailable_reason: str | None
) -> dict[str, Any]:
    """A row of ``connectors/available/``: a read-only one carries no URL, which can hold a key."""
    if editable:
        entry = editor_entry(
            connector, authorized=authorized, unavailable_reason=unavailable_reason
        )
        return {**entry, "editable": True}
    allowed = set(connector.get_allowed_tools())
    held = [tool for tool in connector.get_approved_tools() if tool.name in allowed]
    entry = {
        "id": str(connector.pk),
        "name": connector.name,
        "host": urlsplit(connector.url).hostname or "",
        "enabled": connector.enabled,
        "editable": False,
        "sharedCredential": credential_is_shared(connector),
        "authorized": authorized,
        "tools": sorted(tool.name for tool in held if not tool.app_only),
        "appTools": sorted(tool.name for tool in held if tool.app_only),
    }
    return _with_reason(entry, unavailable_reason)


def _with_reason(entry: dict[str, Any], reason: str | None) -> dict[str, Any]:
    """An empty reason is still one, so only `None` leaves the key out."""
    return entry if reason is None else {**entry, "unavailableReason": reason}


async def list_server_tools(
    connector: Any,
    credential: httpx2.Auth | str | None,
    *,
    on_status: Callable[[int | None], None] | None = None,
) -> list[ToolDefinition]:
    """The server's model tools, then app-only ones; `on_status` hears each call's HTTP error."""
    client = connector_http_client(type(connector).url_policy())
    if on_status is not None:
        _report_status(client, on_status)
    try:
        toolset = connector_server_toolset(connector, credential, http_client=client)
        async with asyncio.timeout(type(connector).connector_limits().call_timeout):
            async with toolset:
                model, app_only = await list_connector_tools(toolset)
    finally:
        with anyio.CancelScope(shield=True):
            await client.aclose()
    return [*model, *app_only]


def _report_status(client: httpx2.AsyncClient, on_status: Callable[[int | None], None]) -> None:
    """`None` as each call starts, then its error: the MCP client's exceptions carry no response."""
    newest: httpx2.Request | None = None

    async def sent(request: httpx2.Request) -> None:
        nonlocal newest
        if _is_call(await request.aread()):
            newest = request
            on_status(None)

    async def answered(response: httpx2.Response) -> None:
        if response.request is newest and not response.is_success:
            on_status(response.status_code)

    client.event_hooks["request"].append(sent)
    client.event_hooks["response"].append(answered)


def _is_call(body: bytes) -> bool:
    """A notification has no `id`, and a reply to the server no `method`."""
    try:
        message = json.loads(body)
    except ValueError:
        return False
    return isinstance(message, dict) and message.keys() >= {"id", "method"}
