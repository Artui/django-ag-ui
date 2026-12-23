from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from typing import Any

from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.actions.surface_actions import surface_actions
from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.recipe import Recipe, RecipeError
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_data import widget_data
from django_spec_agents.widgets.widget_refresh_interval import widget_refresh_interval

_SHOWN_FILE = re.compile(r"(?:^|/)attachments/([^/?#\s]+)/")


def shown_files(operations: Any) -> list[str]:
    """The attachment ids behind every ``attachments/<id>/`` address the operations hold."""
    if isinstance(operations, str):
        return _SHOWN_FILE.findall(operations)
    if isinstance(operations, Mapping):
        operations = operations.values()
    elif not isinstance(operations, list):
        return []
    return [found for value in operations for found in shown_files(value)]


def readable_recipe(widget: AbstractWidget) -> Recipe | None:
    """The recipe, or ``None`` where this release cannot read the stored one."""
    try:
        return widget.get_recipe()
    except RecipeError:
        return None


def widget_row(widget: AbstractWidget) -> dict[str, Any]:
    """What every body says of a widget; a snapshot also names whose data it is and from when."""
    row = {
        "id": str(widget.pk),
        "title": widget.title,
        "scope": widget.scope,
        "mode": widget.mode,
    }
    if widget.mode != WidgetMode.SNAPSHOT:
        return row
    row["savedAt"] = widget.saved_at.isoformat()
    saver: Any = widget.saved_by
    if saver is not None:
        named = getattr(saver, "get_full_name", str)()
        row["savedBy"] = named or saver.get_username()
    return row


def widget_paths(widget: AbstractWidget) -> list[dict[str, str]]:
    """Each data path's binding, the bound ones first; ``""`` is the whole of the data."""
    if widget.mode == WidgetMode.SNAPSHOT:
        return [{"path": "", "binding": "frozen"}]
    recipe = readable_recipe(widget)
    bound = [""] if recipe is None else sorted(recipe.paths)
    frozen = [] if recipe is None else sorted(recipe.frozen)
    return [
        *({"path": pointer, "binding": "bound"} for pointer in bound),
        *({"path": pointer, "binding": "frozen"} for pointer in frozen),
    ]


def widget_actions(widget: AbstractWidget) -> list[dict[str, str]]:
    """Each action the components send, ``bound`` where the widget holds a binding for it."""
    return [
        {"name": name, "binding": "bound" if name in widget.actions else "unbound"}
        for name in surface_actions(widget.operations)
    ]


def is_saver(request: HttpRequest, widget: AbstractWidget) -> bool:
    """Whether this viewer saved the widget, and so may see the values it was saved with."""
    viewer: Any = request.user
    return widget.saved_by_id == viewer.pk


def shown_operations(
    request: HttpRequest, widget: AbstractWidget, last_shown: Mapping[str, ReplayResult] | None
) -> list[dict[str, Any]]:
    """The operations as this viewer may see them: never the saver's value at a bound path."""
    if widget.mode == WidgetMode.SNAPSHOT:
        return widget.operations
    if last_shown is None:
        if is_saver(request, widget):
            return widget.operations
        bound = [path["path"] for path in widget_paths(widget) if path["binding"] == "bound"]
        last_shown = dict.fromkeys(bound, ReplayResult(ReplayStatus.UNAVAILABLE))
    data = apply_path_outcomes(widget_data(widget.operations), last_shown)
    operations = copy.deepcopy(widget.operations)
    for operation in operations:
        if "dataModel" in operation.get("createSurface", {}):
            operation["createSurface"]["dataModel"] = data
        if "updateDataModel" in operation:
            operation["updateDataModel"]["value"] = data
    return operations


def refresh_seconds(policy: WidgetPolicy[Any], request: HttpRequest, widget: AbstractWidget) -> int:
    """The floor between two refreshes of ``widget`` by this viewer, in whole seconds."""
    return math.ceil(widget_refresh_interval(policy, request, widget).total_seconds())


def blank_widget(
    policy: WidgetPolicy[Any],
    request: HttpRequest,
    scope: WidgetScope,
    mode: WidgetMode,
    **content: Any,
) -> AbstractWidget:
    """What the policy is asked about before a save: its saver is set as ``save_widget`` sets it."""
    blank = policy.new_widget(request)
    known = {"scope": scope, "mode": mode, "saved_by": request.user, "operations": []}
    for name, value in {**known, **content}.items():
        setattr(blank, name, value)
    return blank


def may_save(
    policy: WidgetPolicy[Any],
    request: HttpRequest,
    scope: WidgetScope,
    mode: WidgetMode,
    **content: Any,
) -> bool:
    """Whether the policy lets this caller write a new widget of this scope and mode at all."""
    return policy.can_write(request, blank_widget(policy, request, scope, mode, **content))


def offered_modes(policy: WidgetPolicy[Any], request: HttpRequest) -> dict[str, list[str]]:
    """The modes this caller may try in each scope, none where the policy refuses a write."""
    offered: dict[str, list[str]] = {}
    for scope in WidgetScope:
        modes = [mode for mode in WidgetMode if may_save(policy, request, scope, mode)]
        shared = scope is WidgetScope.SHARED and WidgetMode.SNAPSHOT in modes
        if shared and not policy.allows_shared_snapshot(
            request, blank_widget(policy, request, scope, WidgetMode.SNAPSHOT)
        ):
            modes.remove(WidgetMode.SNAPSHOT)
        offered[str(scope)] = [str(mode) for mode in modes]
    return offered


def row_rights(
    policy: WidgetPolicy[Any], request: HttpRequest, widget: AbstractWidget
) -> dict[str, Any]:
    """What a row says this caller may do to ``widget``; its buttons are checked only by a move."""
    live = widget.mode == WidgetMode.LIVE
    recipe = readable_recipe(widget)
    unreadable = live and recipe is None
    try:
        writable = bool(policy.can_write(request, widget))
    except RecipeError:
        if not unreadable:
            raise
        writable = False
    rights: dict[str, Any] = {"scopes": [], "deletable": writable}
    if not writable or unreadable:
        return rights
    moved = copy.copy(widget)
    if widget.scope == WidgetScope.SHARED:
        moved.scope = WidgetScope.PERSONAL
        allowed = policy.keeps_viewer(request, moved)
    else:
        moved.scope = WidgetScope.SHARED
        allowed = policy.can_write(request, moved) and (
            live or policy.allows_shared_snapshot(request, moved)
        )
        if allowed and recipe is not None and recipe.frozen:
            return rights | {"shareRefused": "frozen_path"}
    return rights | {"scopes": [str(moved.scope)] if allowed else []}


__all__ = [
    "blank_widget",
    "is_saver",
    "may_save",
    "offered_modes",
    "readable_recipe",
    "refresh_seconds",
    "row_rights",
    "shown_operations",
    "widget_actions",
    "widget_paths",
    "widget_row",
]
