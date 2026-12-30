from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.db import router, transaction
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
from django_ag_ui.widgets.find_drawn_surface import find_drawn_surface
from django_ag_ui.widgets.save_key import SaveKey
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.utils import (
    lost_buttons,
    lost_paths,
    may_save,
    quoted,
    refuse_unless_1_0,
    shown_files,
    storable,
)
from django_ag_ui.widgets.widget_request_error import WidgetRequestError

_logger = logging.getLogger("django_ag_ui.widgets")
_FIELDS = ("threadId", "messageId", "title", "scope", "timezone", "mode")
_FAILED = frozenset(
    {CompileStatus.TIMED_OUT, CompileStatus.MODEL_FAILED, CompileStatus.UNAVAILABLE}
)
_BIND_FAILED = frozenset({BindStatus.TIMED_OUT, BindStatus.MODEL_FAILED})
_SAVE_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")
_NOT_NOW = "the widget could not be made live now; try again"
_LOST_PATH = (
    "{} would stop refreshing: call the tool that gives it, draw the widget again with "
    "render_a2ui, then update it"
)
_LOST_BUTTON = "the button {} would stop working, since no tool could be bound to it this time"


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
        find: Callable[[HttpRequest, str], AbstractWidget],
        files: Any = None,
    ) -> None:
        self._mount = mount
        self._keep = getattr(files, "keep_for_widget", None)
        self._policy = policy
        self._step_store = step_store
        self._tools = tools
        self._model = model
        self._find = find

    async def save(self, request: HttpRequest, body: dict[str, Any]) -> tuple[AbstractWidget, bool]:
        """The widget and whether this request made it, or an earlier one under its ``saveKey``."""
        fields = _checked(body)
        if "saveKey" not in body:
            return await self._save(request, fields, None), True
        key = SaveKey(request, body)
        try:
            take = sync_to_async(key.take, thread_sensitive=True)
            made = await take(partial(self._find, request))
            if made is not None:
                return made, False
            return await self._save(request, fields, key), True
        except (Exception, asyncio.CancelledError):
            await sync_to_async(key.release, thread_sensitive=True)()
            raise

    async def _save(
        self, request: HttpRequest, fields: dict[str, str], key: SaveKey | None
    ) -> AbstractWidget:
        """The new widget; raises ``WidgetRequestError`` or what ``save_widget`` raises."""
        scope, mode = WidgetScope(fields["scope"]), WidgetMode(fields["mode"])
        surface = await find_drawn_surface(
            self._step_store(request), fields["threadId"], fields["messageId"]
        )
        if surface is None:
            raise WidgetRequestError(404, "no stored run drew that surface")
        refuse_unless_1_0(surface.operations)
        if mode is WidgetMode.LIVE and not await sync_to_async(may_save, thread_sensitive=True)(
            self._policy,
            request,
            scope,
            mode,
            title=fields["title"].strip(),
            operations=surface.operations,
            catalog_id=_catalog_id(surface.operations),
        ):
            raise WidgetRequestError(403, "this caller may not save a widget here")
        draft = await self.draft(
            request, surface, fields["title"], scope, mode, timezone=fields["timezone"]
        )
        return await sync_to_async(self._write, thread_sensitive=True)(request, draft, key)

    async def draft(
        self,
        request: HttpRequest,
        surface: DrawnSurface,
        title: str,
        scope: WidgetScope,
        mode: WidgetMode,
        *,
        timezone: str,
        replaced: AbstractWidget | None = None,
    ) -> WidgetDraft:
        """What to save of ``surface``; refused if ``replaced`` would lose a path or a button."""
        refuse_unless_1_0(surface.operations)
        recipe, actions = None, {}
        if mode is WidgetMode.LIVE:
            recipe, actions = await self._compile(request, surface, timezone, scope, replaced)
        return WidgetDraft(
            title=title,
            scope=scope,
            mode=mode,
            operations=surface.operations,
            recipe=recipe,
            actions=actions,
        )

    def _write(
        self, request: HttpRequest, draft: WidgetDraft, key: SaveKey | None
    ) -> AbstractWidget:
        """All in one call, since a thread ends what it started after its caller is cancelled."""
        with transaction.atomic(using=router.db_for_write(self._mount.model)):
            widget = save_widget(self._policy, request, draft)
            if self._keep is not None:
                self._keep(widget, shown_files(draft.operations), request=request)
        if key is not None:
            key.keep(widget)
        return widget

    async def _compile(
        self,
        request: HttpRequest,
        surface: DrawnSurface,
        timezone: str,
        scope: WidgetScope,
        replaced: AbstractWidget | None,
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
        failed, unasked = compiled.status in _FAILED, bound.status in _BIND_FAILED
        if (failed and (unshared or not compiled.is_live)) or (dead and unasked):
            raise WidgetRequestError(503, _NOT_NOW)
        if replaced is not None:
            if paths := lost_paths(replaced, compiled.recipe, widget_data(surface.operations)):
                raise _lost(_LOST_PATH, paths, failed)
            if buttons := lost_buttons(replaced, surface.operations, actions):
                raise _lost(_LOST_BUTTON, buttons, unasked)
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


def _lost(message: str, names: list[str], failed: bool) -> WidgetRequestError:
    """The refusal that names them, or the one to try again where the model never answered."""
    if failed:
        return WidgetRequestError(503, _NOT_NOW)
    return WidgetRequestError(400, message.format(", ".join(map(quoted, names[:5]))))


def _checked(body: dict[str, Any]) -> dict[str, str]:
    """The request's own fields; anything else it holds, a recipe or a binding, is dropped."""
    save_key = body.get("saveKey", "absent")
    if not isinstance(save_key, str) or not _SAVE_KEY.fullmatch(save_key):
        raise WidgetRequestError(400, "saveKey must be 1 to 128 of A-Za-z0-9_-", field="saveKey")
    fields: dict[str, str] = {}
    for name in _FIELDS:
        value = body.get(name, "live" if name == "mode" else None)
        if not isinstance(value, str) or not value.strip() or not storable(value):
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
