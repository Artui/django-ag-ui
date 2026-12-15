from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.surface_actions import surface_actions
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.types.bind_status import BindStatus
from django_spec_agents.widgets.actions.utils import unsent_keys
from django_spec_agents.widgets.compiler import CompileStatus, compile_recipe
from django_spec_agents.widgets.recipe import Recipe
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_data import widget_data

from django_ag_ui.agent.types.widget_tools import WidgetTools
from django_ag_ui.constants import A2UI_VERSION_1_0
from django_ag_ui.widgets.find_drawn_surface import find_drawn_surface
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.utils import may_save
from django_ag_ui.widgets.widget_request_error import WidgetRequestError

_logger = logging.getLogger("django_ag_ui.widgets")
_FIELDS = ("threadId", "messageId", "title", "scope", "timezone", "mode")
_FAILED = frozenset(
    {CompileStatus.TIMED_OUT, CompileStatus.MODEL_FAILED, CompileStatus.UNAVAILABLE}
)
_BIND_FAILED = frozenset({BindStatus.TIMED_OUT, BindStatus.MODEL_FAILED})
_NOT_1_0 = "only a surface drawn in A2UI 1.0 can be saved; this one's catalog does not declare 1.0"


class WidgetSaver:
    """Saves the surface a save names from the caller's own stored run, never from the body."""

    def __init__(
        self,
        mount: WidgetMount,
        policy: WidgetPolicy[Any],
        *,
        step_store: Callable[[HttpRequest], Any],
        tools: Callable[[HttpRequest], Awaitable[WidgetTools]],
        model: Callable[[HttpRequest], Any],
    ) -> None:
        self._mount = mount
        self._policy = policy
        self._step_store = step_store
        self._tools = tools
        self._model = model

    async def save(self, request: HttpRequest, body: dict[str, Any]) -> AbstractWidget:
        """The saved widget; raises ``WidgetRequestError`` or what ``save_widget`` raises."""
        fields = _checked(body)
        scope, mode = WidgetScope(fields["scope"]), WidgetMode(fields["mode"])
        surface = await find_drawn_surface(
            self._step_store(request), fields["threadId"], fields["messageId"]
        )
        if surface is None:
            raise WidgetRequestError(404, "no stored run drew that surface")
        if any(operation.get("version") != A2UI_VERSION_1_0 for operation in surface.operations):
            raise WidgetRequestError(400, _NOT_1_0)
        recipe, actions = None, {}
        if mode is WidgetMode.LIVE:
            if not await sync_to_async(may_save, thread_sensitive=True)(
                self._policy,
                request,
                scope,
                mode,
                title=fields["title"].strip(),
                operations=surface.operations,
                catalog_id=_catalog_id(surface.operations),
            ):
                raise WidgetRequestError(403, "this caller may not save a widget here")
            recipe, actions = await self._compile(request, surface, fields["timezone"], scope)
        draft = WidgetDraft(
            title=fields["title"],
            scope=scope,
            mode=mode,
            operations=surface.operations,
            recipe=recipe,
            actions=actions,
        )
        return await sync_to_async(save_widget, thread_sensitive=True)(self._policy, request, draft)

    async def _compile(
        self, request: HttpRequest, surface: DrawnSurface, timezone: str, scope: WidgetScope
    ) -> tuple[Recipe, dict[str, ActionBinding]]:
        """The recipe and the buttons' bindings, worked out side by side within one deadline."""
        await self._throttled(request)
        tools = await self._tools(request)
        model = await sync_to_async(self._model, thread_sensitive=True)(request)
        sent = surface_actions(surface.operations)
        hosts = self._hosts_own(sent)
        compiling = compile_recipe(
            surface.messages,
            surface.call_id,
            widget_data(surface.operations),
            model=model,
            evaluator=self._mount.evaluator,
            timezone=timezone,
            toolsets=tools.toolsets,
            capabilities=tools.capabilities,
            deps=tools.deps,
            audit_logger=tools.audit_logger,
            guard=tools.guard,
            read_only_tools=self._mount.read_only_tools,
            client_tools=self._mount.client_tools,
            call_limit=self._mount.call_limit,
        )
        binding = bind_actions(
            surface.operations,
            action_tools=self._mount.action_tools if sent.keys() - hosts.keys() else (),
            scope=scope,
            model=model,
            toolsets=tools.toolsets,
            capabilities=tools.capabilities,
            deps=tools.deps,
            audit_logger=tools.audit_logger,
            read_only_tools=self._mount.read_only_tools,
        )
        compiled, bound = await asyncio.gather(compiling, binding)
        actions = bound.actions | hosts
        unshared = scope is WidgetScope.SHARED and bool(compiled.frozen)
        dead = not compiled.is_live and not actions
        if (compiled.status in _FAILED and (unshared or not compiled.is_live)) or (
            dead and bound.status in _BIND_FAILED
        ):
            raise WidgetRequestError(503, "the widget could not be made live now; try again")
        if dead:
            message = "nothing in this widget can be refreshed or acted on"
            raise WidgetRequestError(400, message, field="mode")
        return compiled.recipe, actions

    def _hosts_own(self, sent: Mapping[str, list[dict[str, Any]]]) -> dict[str, ActionBinding]:
        """The mount's bindings this surface can use: every component sends what they read."""
        own = {name: binding for name, binding in self._mount.actions.items() if name in sent}
        for name in [name for name, binding in own.items() if unsent_keys(binding, sent[name])]:
            _logger.warning("A surface sends %r without what WidgetMount.actions reads", name)
            del own[name]
        return own

    async def _throttled(self, request: HttpRequest) -> None:
        throttle = self._mount.throttle
        if throttle is None:
            return
        wait = await sync_to_async(throttle.consume, thread_sensitive=True)(request)
        if wait is not None:
            raise WidgetRequestError(429, "too many live saves; try again later", retry_after=wait)


def _catalog_id(operations: list[dict[str, Any]]) -> str:
    """The catalog the surface names, as ``save_widget`` reads it."""
    created = (operation.get("createSurface") or {} for operation in operations)
    return next((body["catalogId"] for body in created if body.get("catalogId")), "")


def _storable(text: str) -> bool:
    """Whether a database column takes it: no NUL, and no half of a surrogate pair."""
    return not any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in text)


def _checked(body: dict[str, Any]) -> dict[str, str]:
    """The request's own fields; anything else it holds, a recipe or a binding, is dropped."""
    fields: dict[str, str] = {}
    for name in _FIELDS:
        value = body.get(name, "live" if name == "mode" else None)
        if not isinstance(value, str) or not value.strip() or not _storable(value):
            raise WidgetRequestError(400, f"{name} must be a non-empty string", field=name)
        fields[name] = value
    if fields["scope"] not in list(WidgetScope):
        raise WidgetRequestError(400, "scope must be personal or shared", field="scope")
    if fields["mode"] not in list(WidgetMode):
        raise WidgetRequestError(400, "mode must be live or snapshot", field="mode")
    try:
        ZoneInfo(fields["timezone"])
    except (KeyError, OSError, ValueError):
        raise WidgetRequestError(400, "unknown timezone", field="timezone") from None
    return fields


__all__ = ["WidgetSaver"]
