from __future__ import annotations

import logging
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import DatabaseError, router, transaction
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorUrlRefusedError,
    connector_credential,
    credential_user,
    delete_connector,
    snapshot_tool,
)
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors.types.connector_mount import ConnectorMount
from django_ag_ui.connectors.utils import (
    ConnectorRequestError,
    credential_is_shared,
    editor_entry,
    find,
    json_object,
    list_server_tools,
)

_logger = logging.getLogger("django_ag_ui.connectors")
_WRITES = frozenset({"POST", "PUT", "PATCH"})
_ENTRY_FIELDS = ["name", "enabled", "approved_tools", "allowed_tools", "always_allowed_tools"]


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
        if request.method == "PATCH":
            await sync_to_async(self._toggle, thread_sensitive=True)(request, connector)
            return JsonResponse(await self._entry(request, connector))
        body = json_object(request)
        tools = await sync_to_async(self._reviewed, thread_sensitive=True)(request, connector, body)
        viewed = any("viewUri" in tool or tool.get("appOnly") for tool in tools)
        live = await self._server_tools(request, connector) if viewed else []
        await sync_to_async(self._update, thread_sensitive=True)(connector, body, tools, live)
        return JsonResponse(await self._entry(request, connector))

    async def _test(self, request: HttpRequest, connector_id: str) -> HttpResponseBase:
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        connector = await self._one(request, connector_id)
        tools = await self._server_tools(request, connector)
        listing = await sync_to_async(self._listing, thread_sensitive=True)(
            request, connector, tools
        )
        return JsonResponse(listing)

    async def _server_tools(self, request: HttpRequest, connector: Any) -> list[ToolDefinition]:
        try:
            credential = await connector_credential(connector, self._mount.store, request.user)
        except Exception:
            _logger.exception("The credential of connector %s could not be read.", connector.pk)
            message = "Sign in to this connector again."
            raise ConnectorRequestError(message, status=409, kind="needs_sign_in") from None
        # The rule `connector_view_toolset` refuses by: a run and a view send this member nowhere.
        if credential is None and not credential_is_shared(connector):
            message = "Sign in to this connector first."
            raise ConnectorRequestError(message, status=409, kind="needs_sign_in")
        status: int | None = None

        def answered(code: int | None) -> None:
            nonlocal status
            status = code

        try:
            return await list_server_tools(connector, credential, on_status=answered)
        except ConnectorUrlRefusedError as error:
            raise ConnectorRequestError(str(error), status=422, kind="refused") from None
        except Exception as error:
            failed = _type_names(error) + (f" (HTTP {status})" if status is not None else "")
            _logger.error("Listing the tools of connector %s failed: %s.", connector.pk, failed)
            message = "The server did not list its tools."
            raise ConnectorRequestError(message, status=502, kind="unreachable") from None

    async def _one(self, request: HttpRequest, connector_id: str) -> Any:
        rows = await sync_to_async(self._writable, thread_sensitive=True)(request)
        return find(rows, connector_id)

    async def _entry(self, request: HttpRequest, connector: Any) -> dict[str, Any]:
        try:
            held = await self._mount.store.get(connector, credential_user(connector, request.user))
        except Exception:
            _logger.exception("The credential of connector %s could not be read.", connector.pk)
            held = None
        return editor_entry(connector, authorized=held is not None)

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
        user = getattr(request, "user", None)
        stored = isinstance(user, get_user_model()) and not user._state.adding
        if connector.created_by_id is None and stored:
            connector.created_by = user
        if not self._policy.can_write(request, connector):
            raise ConnectorRequestError("You may not add this connector.", status=403)
        _save(connector)
        return connector

    def _reviewed(
        self, request: HttpRequest, connector: Any, body: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The PUT's tools, once every rule that needs no server has passed."""
        if "url" in body and body["url"] != connector.url:
            raise ConnectorRequestError(
                "A connector's URL cannot change: remove it and add it again.", field="url"
            )
        if "sharedCredential" in body and body["sharedCredential"] != credential_is_shared(
            connector
        ):
            raise ConnectorRequestError(
                "Whether a connector's credential is shared cannot change: remove it and add it"
                " again.",
                field="sharedCredential",
            )
        _text(body, "name")
        tools = _tools(body)
        app_only = {entry.name for entry in connector.get_approved_tools() if entry.app_only}
        for tool in tools:
            if tool["alwaysAllowed"] and tool["name"] in app_only:
                message = f"{tool['name']} is only for a view to call: it cannot be always allowed."
                raise ConnectorRequestError(message, field="tools")
            if tool["alwaysAllowed"] and not self._policy.can_always_allow(
                request, connector, tool["name"]
            ):
                raise ConnectorRequestError(
                    f"You may not always allow {tool['name']}.", status=403, field="tools"
                )
        return tools

    def _update(
        self,
        connector: Any,
        body: dict[str, Any],
        tools: list[dict[str, Any]],
        live: list[ToolDefinition],
    ) -> None:
        connector.name = _text(body, "name")
        connector.set_approved_tools(_approve(connector.get_approved_tools(), tools, live))
        connector.allowed_tools = sorted(t["name"] for t in tools if t["allowed"])
        connector.always_allowed_tools = sorted(t["name"] for t in tools if t["alwaysAllowed"])
        _save(connector, ["name", "approved_tools", "allowed_tools", "always_allowed_tools"])
        _read_again(connector, ["enabled"])

    def _toggle(self, request: HttpRequest, connector: Any) -> None:
        enabled = json_object(request).get("enabled")
        if not isinstance(enabled, bool):
            raise ConnectorRequestError(
                "PATCH takes {'enabled': true} or {'enabled': false}.", field="enabled"
            )
        connector.enabled = enabled
        _save_fields(connector, ["enabled"])
        _read_again(connector, _ENTRY_FIELDS)

    def _listing(
        self, request: HttpRequest, connector: Any, tools: list[ToolDefinition]
    ) -> dict[str, Any]:
        """The server's tools against the approved snapshot; nothing is turned on."""
        approved = {entry.name: entry for entry in connector.get_approved_tools()}
        allowed = connector.get_allowed_tools()
        always = connector.get_always_allowed_tools()
        listed: list[dict[str, Any]] = []
        app_tools: list[dict[str, Any]] = []
        for tool_def in tools:
            snapshot = snapshot_tool(tool_def)
            held = approved.get(tool_def.name)
            status = "new" if held is None else "approved" if held == snapshot else "changed"
            (app_tools if snapshot.app_only else listed).append(
                {
                    "viewUri": snapshot.view_uri,
                    "viewChanged": _view_changed(held, snapshot),
                    "name": tool_def.name,
                    "description": tool_def.description or "",
                    "inputSchema": tool_def.parameters_json_schema,
                    "schemaHash": snapshot.schema_hash,
                    "status": status,
                    "allowed": tool_def.name in allowed,
                    "alwaysAllowed": tool_def.name in always,
                    "canAlwaysAllow": not snapshot.app_only
                    and self._policy.can_always_allow(request, connector, tool_def.name),
                }
            )
        offered = {tool_def.name for tool_def in tools}
        removed = sorted(set(approved) - offered)
        return {"tools": listed, "appTools": app_tools, "removed": removed}


def _type_names(error: BaseException) -> str:
    """Class names only, of `error` and all behind it: a message or traceback can quote a key."""
    names: dict[str, None] = {}
    seen: set[int] = set()
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        names[type(current).__name__] = None
        if isinstance(current, BaseExceptionGroup):
            waiting += current.exceptions
        waiting += [current.__cause__, current.__context__]
    return ", ".join(names)


def _view_changed(held: ApprovedTool | None, snapshot: ApprovedTool) -> bool:
    """`held is not None` only narrows; each other conjunct fails a case in the Test view test."""
    return (
        held is not None
        and held == snapshot
        and snapshot.view_uri is not None
        and held.view_uri != snapshot.view_uri
    )


def _approve(
    held: tuple[ApprovedTool, ...], tools: list[dict[str, Any]], live: list[ToolDefinition]
) -> list[ApprovedTool]:
    """A tool echoing `viewUri` or `appOnly` is checked against the listing; the rest keep held."""
    offered = {tool_def.name: snapshot_tool(tool_def) for tool_def in live}
    kept = {entry.name: entry for entry in held}
    approved = []
    for tool in tools:
        if "viewUri" in tool or tool.get("appOnly"):
            approved.append(_confirmed(tool, offered.get(tool["name"])))
            continue
        old = kept.get(tool["name"])
        same = old if old is not None and old.schema_hash == tool["schemaHash"] else None
        view, app_only = (same.view_uri, same.app_only) if same is not None else (None, False)
        approved.append(ApprovedTool(tool["name"], tool["schemaHash"], view, app_only))
    return approved


def _confirmed(tool: dict[str, Any], snapshot: ApprovedTool | None) -> ApprovedTool:
    """The live snapshot if hash, view and audience match: the misdescribes and audience tests."""
    if snapshot is None:
        message = f"{tool['name']} is no longer listed by the server: test again."
        raise ConnectorRequestError(message, status=409, field="tools")
    if (
        snapshot.schema_hash != tool["schemaHash"]
        or snapshot.view_uri != tool.get("viewUri")
        or snapshot.app_only != tool.get("appOnly", False)
    ):
        raise ConnectorRequestError(
            f"{tool['name']} changed on the server since it was reviewed: test again.",
            status=409,
            field="tools",
        )
    return snapshot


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
            "'tools' is a list of {name, schemaHash, allowed, alwaysAllowed[, viewUri, appOnly]}.",
            field="tools",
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
        and isinstance(tool.get("viewUri", ""), str | None)
        and isinstance(tool.get("appOnly", False), bool)
        and not (tool.get("appOnly") and tool.get("alwaysAllowed"))
    )


def _save(connector: Any, only: list[str] | None = None) -> None:
    try:
        connector.full_clean()
    except ValidationError as error:
        # A deleted row is checked as a new one, so its URL may be refused: that is a 404.
        if only is not None and not _is_stored(connector):
            raise _gone() from None
        field, messages = next(iter(error.message_dict.items()))
        raise ConnectorRequestError(" ".join(messages), field=field) from None
    if only is None:
        connector.save()
    else:
        _save_fields(connector, only)


def _save_fields(connector: Any, fields: list[str]) -> None:
    """A plain `save()` would undo a turn-off, or re-insert a row deleted since it was read."""
    try:
        with transaction.atomic(using=_write_database(connector)):
            connector.save(update_fields=[*fields, "updated_at"])
    except (DatabaseError, ConnectorUrlRefusedError):
        if _is_stored(connector):
            raise
        raise _gone() from None


def _read_again(connector: Any, fields: list[str]) -> None:
    """From the database just written, for the answer: a replica may not have the write yet."""
    try:
        connector.refresh_from_db(using=_write_database(connector), fields=fields)
    except type(connector).DoesNotExist:
        raise _gone() from None


def _is_stored(connector: Any) -> bool:
    rows = type(connector)._base_manager.using(_write_database(connector))
    return rows.filter(pk=connector.pk).exists()


def _write_database(connector: Any) -> str:
    return router.db_for_write(type(connector), instance=connector)


def _gone() -> ConnectorRequestError:
    return ConnectorRequestError("not found", status=404)


__all__ = ["ConnectorEditorView"]
