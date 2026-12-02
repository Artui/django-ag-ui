from __future__ import annotations

from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorUrlRefusedError,
    credential_user,
    delete_connector,
    snapshot_tool,
)
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors.types.connector_mount import ConnectorMount
from django_ag_ui.connectors.utils import (
    ConnectorRequestError,
    editor_entry,
    find,
    json_object,
    list_server_tools,
)

_WRITES = frozenset({"POST", "PUT", "PATCH"})


class ConnectorEditorView:
    """The connectors editor, mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with
    ``connectors=`` and ``connector_editor=True`` at ``connectors/``, ``connectors/<id>/`` and
    ``connectors/<id>/test/``.

    It lists and touches only the connectors the caller sees *and* the policy's ``can_write``
    admits; any other ``<id>`` is a ``404``. The wire is on the [Connectors](connectors.md)
    page. CSRF-checked unless ``csrf_exempt=True`` is passed; a write must be
    ``application/json`` (else ``415``).
    """

    def __init__(
        self,
        mount: ConnectorMount,
        *,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._mount = mount
        self._policy = mount.policy
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True
        markcoroutinefunction(cast("Any", self))

    async def __call__(
        self, request: HttpRequest, connector_id: str | None = None, action: str | None = None
    ) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        if request.method in _WRITES and request.content_type != "application/json":
            return JsonResponse({"error": "a write must be application/json"}, status=415)
        try:
            if connector_id is None:
                return await self._collection(request)
            if action == "test":
                return await self._test(request, connector_id)
            return await self._item(request, connector_id)
        except ConnectorRequestError as error:
            return JsonResponse(error.body(), status=error.status)

    async def _collection(self, request: HttpRequest) -> HttpResponseBase:
        if request.method == "GET":
            rows = await sync_to_async(self._writable, thread_sensitive=True)(request)
            return JsonResponse({"connectors": [await self._entry(request, row) for row in rows]})
        if request.method == "POST":
            created = await sync_to_async(self._create, thread_sensitive=True)(request)
            return JsonResponse(await self._entry(request, created), status=201)
        return HttpResponseNotAllowed(["GET", "POST"])

    async def _item(self, request: HttpRequest, connector_id: str) -> HttpResponseBase:
        if request.method not in ("PUT", "PATCH", "DELETE"):
            return HttpResponseNotAllowed(["PUT", "PATCH", "DELETE"])
        connector = await self._one(request, connector_id)
        if request.method == "DELETE":
            await delete_connector(connector, self._mount.store)
            return HttpResponse(status=204)
        write = self._update if request.method == "PUT" else self._toggle
        await sync_to_async(write, thread_sensitive=True)(request, connector)
        return JsonResponse(await self._entry(request, connector))

    async def _test(self, request: HttpRequest, connector_id: str) -> HttpResponseBase:
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        connector = await self._one(request, connector_id)
        credential = await self._mount.store.get(
            connector, credential_user(connector, request.user)
        )
        try:
            tools = await list_server_tools(connector, credential)
        except ConnectorUrlRefusedError as error:
            return JsonResponse({"error": str(error), "status": "refused"}, status=422)
        except Exception:
            body = {"error": "The server did not list its tools.", "status": "unreachable"}
            return JsonResponse(body, status=502)
        listing = await sync_to_async(self._listing, thread_sensitive=True)(
            request, connector, tools
        )
        return JsonResponse(listing)

    async def _one(self, request: HttpRequest, connector_id: str) -> Any:
        rows = await sync_to_async(self._writable, thread_sensitive=True)(request)
        return find(rows, connector_id)

    async def _entry(self, request: HttpRequest, connector: Any) -> dict[str, Any]:
        credential = await self._mount.store.get(
            connector, credential_user(connector, request.user)
        )
        return editor_entry(connector, authorized=credential is not None)

    def _writable(self, request: HttpRequest) -> list[Any]:
        """Every connector the caller sees that ``can_write`` admits: the only ones it may touch."""
        visible = self._policy.visible(request)
        return [row for row in visible if self._policy.can_write(request, row)]

    def _create(self, request: HttpRequest) -> Any:
        body = json_object(request)
        connector = self._policy.new_connector(request)
        connector.name = _text(body, "name")
        connector.url = _text(body, "url")
        connector.shared_credential = _shared(body)
        if not self._policy.can_write(request, connector):
            raise ConnectorRequestError("You may not add this connector.", status=403)
        _save(connector)
        return connector

    def _update(self, request: HttpRequest, connector: Any) -> None:
        body = json_object(request)
        if "url" in body and body["url"] != connector.url:
            raise ConnectorRequestError(
                "A connector's URL cannot change: remove it and add it again.", field="url"
            )
        if "sharedCredential" in body and body["sharedCredential"] != connector.shared_credential:
            raise ConnectorRequestError(
                "Whether a connector's credential is shared cannot change: remove it and add it"
                " again.",
                field="sharedCredential",
            )
        connector.name = _text(body, "name")
        tools = _tools(body)
        for tool in tools:
            if tool["alwaysAllowed"] and not self._policy.can_always_allow(
                request, connector, tool["name"]
            ):
                raise ConnectorRequestError(
                    f"You may not always allow {tool['name']}.", status=403, field="tools"
                )
        connector.set_approved_tools(ApprovedTool(t["name"], t["schemaHash"]) for t in tools)
        connector.allowed_tools = sorted(t["name"] for t in tools if t["allowed"])
        connector.always_allowed_tools = sorted(t["name"] for t in tools if t["alwaysAllowed"])
        _save(connector)

    def _toggle(self, request: HttpRequest, connector: Any) -> None:
        enabled = json_object(request).get("enabled")
        if not isinstance(enabled, bool):
            raise ConnectorRequestError(
                "PATCH takes {'enabled': true} or {'enabled': false}.", field="enabled"
            )
        connector.enabled = enabled
        connector.save(update_fields=["enabled", "updated_at"])

    def _listing(
        self, request: HttpRequest, connector: Any, tools: list[ToolDefinition]
    ) -> dict[str, Any]:
        """The server's tools against the approved snapshot; nothing is turned on."""
        approved = {entry.name: entry for entry in connector.get_approved_tools()}
        allowed = connector.get_allowed_tools()
        always = connector.get_always_allowed_tools()
        listed = []
        for tool_def in tools:
            snapshot = snapshot_tool(tool_def)
            held = approved.get(tool_def.name)
            status = "new" if held is None else "approved" if held == snapshot else "changed"
            listed.append(
                {
                    "name": tool_def.name,
                    "description": tool_def.description or "",
                    "inputSchema": tool_def.parameters_json_schema,
                    "schemaHash": snapshot.schema_hash,
                    "status": status,
                    "allowed": tool_def.name in allowed,
                    "alwaysAllowed": tool_def.name in always,
                    "canAlwaysAllow": self._policy.can_always_allow(
                        request, connector, tool_def.name
                    ),
                }
            )
        offered = {tool_def.name for tool_def in tools}
        return {"tools": listed, "removed": sorted(set(approved) - offered)}


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConnectorRequestError(f"A connector needs {key!r} as a string.", field=key)
    return value.strip()


def _shared(body: dict[str, Any]) -> bool:
    shared = body.get("sharedCredential", False)
    if not isinstance(shared, bool):
        raise ConnectorRequestError("'sharedCredential' is a boolean.", field="sharedCredential")
    return shared


def _tools(body: dict[str, Any]) -> list[dict[str, Any]]:
    tools = body.get("tools")
    if not isinstance(tools, list) or not all(_is_tool(tool) for tool in tools):
        raise ConnectorRequestError(
            "'tools' is a list of {name, schemaHash, allowed, alwaysAllowed}.", field="tools"
        )
    return tools


def _is_tool(tool: Any) -> bool:
    """Each conjunct has a test in test_connector_editor_view's malformed-tools cases."""
    return (
        isinstance(tool, dict)
        and isinstance(tool.get("name"), str)
        and isinstance(tool.get("schemaHash"), str)
        and isinstance(tool.get("allowed"), bool)
        and isinstance(tool.get("alwaysAllowed"), bool)
    )


def _save(connector: Any) -> None:
    try:
        connector.full_clean()
    except ValidationError as error:
        field, messages = next(iter(error.message_dict.items()))
        raise ConnectorRequestError(" ".join(messages), field=field) from None
    connector.save()


__all__ = ["ConnectorEditorView"]
