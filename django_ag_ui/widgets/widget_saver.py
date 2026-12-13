from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.compiler import CompileStatus, compile_recipe
from django_spec_agents.widgets.recipe import Recipe
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_data import widget_data

from django_ag_ui.widgets.find_drawn_surface import find_drawn_surface
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.types.widget_tools import WidgetTools
from django_ag_ui.widgets.widget_request_error import WidgetRequestError

_FIELDS = ("threadId", "messageId", "title", "scope", "timezone", "mode")
_FAILED = frozenset(
    {CompileStatus.TIMED_OUT, CompileStatus.MODEL_FAILED, CompileStatus.UNAVAILABLE}
)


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
        recipe = None
        if mode is WidgetMode.LIVE:
            recipe = await self._compile(request, surface, fields["timezone"], scope)
        draft = WidgetDraft(
            title=fields["title"],
            scope=scope,
            mode=mode,
            operations=surface.operations,
            recipe=recipe,
        )
        return await sync_to_async(save_widget, thread_sensitive=True)(self._policy, request, draft)

    async def _compile(
        self, request: HttpRequest, surface: DrawnSurface, timezone: str, scope: WidgetScope
    ) -> Recipe:
        await self._throttled(request)
        tools = await self._tools(request)
        compiled = await compile_recipe(
            surface.messages,
            surface.call_id,
            widget_data(surface.operations),
            model=await sync_to_async(self._model, thread_sensitive=True)(request),
            evaluator=self._mount.evaluator,
            timezone=timezone,
            toolsets=tools.toolsets,
            deps=tools.deps,
            audit_logger=tools.audit_logger,
            guard=tools.guard,
            read_only_tools=self._mount.read_only_tools,
            client_tools=self._mount.client_tools,
        )
        unshared = scope is WidgetScope.SHARED and bool(compiled.frozen)
        if compiled.status in _FAILED and (unshared or not compiled.is_live):
            raise WidgetRequestError(503, "the widget could not be made live now; try again")
        if not compiled.is_live:
            raise WidgetRequestError(400, "nothing in this widget can be refreshed", field="mode")
        return compiled.recipe

    async def _throttled(self, request: HttpRequest) -> None:
        throttle = self._mount.throttle
        if throttle is None:
            return
        wait = await sync_to_async(throttle.consume, thread_sensitive=True)(request)
        if wait is not None:
            raise WidgetRequestError(429, "too many live saves; try again later", retry_after=wait)


def _checked(body: dict[str, Any]) -> dict[str, str]:
    """The request's own fields; anything else it holds, a recipe or a binding, is dropped."""
    fields: dict[str, str] = {}
    for name in _FIELDS:
        value = body.get(name, "live" if name == "mode" else None)
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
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
