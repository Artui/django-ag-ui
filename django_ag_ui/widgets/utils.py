from __future__ import annotations

import copy
import math
import re
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django_spec_agents.utils import sync_answer
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.actions.surface_actions import surface_actions
from django_spec_agents.widgets.actions.utils import surface_components
from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.recipe import Recipe, RecipeError
from django_spec_agents.widgets.recipe.utils import find_pointer, pointer_tokens
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_data import widget_data
from django_spec_agents.widgets.widget_refresh_interval import widget_refresh_interval

from django_ag_ui.constants import A2UI_VERSION_1_0
from django_ag_ui.widgets.widget_request_error import WidgetRequestError

READ_WIDGET_TOOL_NAME = "read_widget"
UPDATE_WIDGET_TOOL_NAME = "update_widget"
WIDGET_REFUSAL = "This widget is not available to the person you are talking to."
QUOTED_CHARS = 200
_NOT_1_0 = "only a surface drawn in A2UI 1.0 can be saved; this one's catalog does not declare 1.0"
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
        row["savedBy"] = person_name(saver)
    return row


def person_name(person: Any) -> str:
    """What a page shows for an account: the full name, else the user name."""
    return getattr(person, "get_full_name", str)() or person.get_username()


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
    blank = blank_widget(policy, request, scope, mode, **content)
    return bool(sync_answer(policy.can_write(request, blank)))


def may_write(policy: WidgetPolicy[Any], request: HttpRequest, widget: AbstractWidget) -> bool:
    """Whether the policy admits a write of ``widget``; no if it reads a recipe nobody can."""
    try:
        return bool(sync_answer(policy.can_write(request, widget)))
    except RecipeError:
        if widget.mode != WidgetMode.LIVE or readable_recipe(widget) is not None:
            raise
        return False


def may_save_own(policy: WidgetPolicy[Any], request: HttpRequest) -> bool:
    """Whether the policy admits a new widget of this caller's, in some scope and mode."""
    try:
        return any(offered_modes(policy, request).values())
    except PermissionDenied:
        return False


def lost_paths(widget: AbstractWidget, recipe: Recipe, data: Any) -> list[str]:
    """What ``widget`` refreshes, ``data`` still holds and ``recipe`` freezes, whole or in part."""
    old = readable_recipe(widget)
    frozen = [pointer_tokens(pointer) for pointer in recipe.frozen]
    return [
        pointer
        for pointer in ([] if old is None else sorted(old.paths))
        if _holds(data, pointer) and any(_overlap(pointer_tokens(pointer), t) for t in frozen)
    ]


def _holds(data: Any, pointer: str) -> bool:
    """The empty pointer is the whole document, which `find_pointer` refuses."""
    try:
        find_pointer(data, pointer)
    except ValueError:
        return not pointer_tokens(pointer)
    return True


def newly_frozen(widget: AbstractWidget, recipe: Recipe) -> list[str]:
    """The paths ``recipe`` freezes that no frozen path of ``widget`` held before."""
    old = readable_recipe(widget)
    before = [] if old is None else old.frozen
    return [pointer for pointer in sorted(recipe.frozen) if not _within(pointer, before)]


def no_longer_bound(widget: AbstractWidget, recipe: Recipe, data: Any) -> list[str]:
    """What ``widget`` binds and ``recipe`` does not, unless in a whole where ``data`` holds it."""
    old = readable_recipe(widget)
    return [
        pointer
        for pointer in ([] if old is None else sorted(old.paths))
        if not (_holds(data, pointer) and _within(pointer, recipe.paths))
    ]


def _within(pointer: str, others: Iterable[str]) -> bool:
    """Whether the pointer is one of the others or inside one."""
    tokens = pointer_tokens(pointer)
    return any(tokens[: len(other)] == other for other in map(pointer_tokens, others))


def lost_buttons(widget: AbstractWidget, operations: Any, actions: Collection[str]) -> list[str]:
    """The unbound actions a bound button of ``widget`` now sends, its own or one in its place."""
    bound = widget.actions.keys()
    before, lost = _sent_by_component(widget.operations), set(bound)
    for component, sent in _sent_by_component(operations).items():
        had = before.get(component, set())
        if (had & bound) - sent:
            lost |= sent - had
    return [name for name in surface_actions(operations) if name in lost - set(actions)]


def newly_unbound(widget: AbstractWidget, operations: Any, actions: Collection[str]) -> list[str]:
    """The actions ``operations`` send that nothing binds and ``widget`` did not send before."""
    before = surface_actions(widget.operations)
    return [name for name in surface_actions(operations) if name not in {*before, *actions}]


def _sent_by_component(operations: Any) -> dict[str, set[str]]:
    """The names of the actions each component sends, by its id."""
    return {
        component["id"]: set(surface_actions([{"updateComponents": {"components": [component]}}]))
        for component in surface_components(operations)
        if isinstance(component, dict) and isinstance(component.get("id"), str)
    }


def _overlap(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Whether two pointers are equal or one is inside the other."""
    shorter = min(len(one), len(other))
    return one[:shorter] == other[:shorter]


def refuse_unless_1_0(operations: list[dict[str, Any]]) -> None:
    """Raise for a surface in another version of A2UI, which no saved widget holds."""
    if any(operation.get("version") != A2UI_VERSION_1_0 for operation in operations):
        raise WidgetRequestError(400, _NOT_1_0)


def storable(text: str) -> bool:
    """Whether a database column takes it: no NUL, and no half of a surrogate pair."""
    return not any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in text)


def quoted(text: str) -> str:
    """Another person's text as a short quotation on one line."""
    return repr(text if len(text) <= QUOTED_CHARS else f"{text[: QUOTED_CHARS - 3]}...")


def offered_modes(policy: WidgetPolicy[Any], request: HttpRequest) -> dict[str, list[str]]:
    """The modes this caller may try in each scope, none where the policy refuses a write."""
    offered: dict[str, list[str]] = {}
    for scope in WidgetScope:
        modes = [mode for mode in WidgetMode if may_save(policy, request, scope, mode)]
        shared = scope is WidgetScope.SHARED and WidgetMode.SNAPSHOT in modes
        if shared and not sync_answer(
            policy.allows_shared_snapshot(
                request, blank_widget(policy, request, scope, WidgetMode.SNAPSHOT)
            )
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
    writable = may_write(policy, request, widget)
    rights: dict[str, Any] = {"scopes": [], "deletable": writable}
    if not writable or (live and recipe is None):
        return rights
    moved = copy.copy(widget)
    if widget.scope == WidgetScope.SHARED:
        moved.scope = WidgetScope.PERSONAL
        allowed = sync_answer(policy.keeps_viewer(request, moved))
    else:
        moved.scope = WidgetScope.SHARED
        allowed = sync_answer(policy.can_write(request, moved)) and (
            live or sync_answer(policy.allows_shared_snapshot(request, moved))
        )
        if allowed and recipe is not None and recipe.frozen:
            return rights | {"shareRefused": "frozen_path"}
    return rights | {"scopes": [str(moved.scope)] if allowed else []}


__all__ = [
    "QUOTED_CHARS",
    "READ_WIDGET_TOOL_NAME",
    "UPDATE_WIDGET_TOOL_NAME",
    "WIDGET_REFUSAL",
    "blank_widget",
    "is_saver",
    "lost_buttons",
    "lost_paths",
    "may_save",
    "may_save_own",
    "may_write",
    "newly_frozen",
    "newly_unbound",
    "no_longer_bound",
    "offered_modes",
    "person_name",
    "quoted",
    "readable_recipe",
    "refresh_seconds",
    "refuse_unless_1_0",
    "row_rights",
    "shown_operations",
    "storable",
    "widget_actions",
    "widget_paths",
    "widget_row",
]
