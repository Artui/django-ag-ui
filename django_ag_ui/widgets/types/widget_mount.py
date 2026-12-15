from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from django.core.exceptions import ImproperlyConfigured
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.recipe import RecipeEvaluator
from django_spec_agents.widgets.recipe.types.default_call_limit import DEFAULT_CALL_LIMIT
from django_spec_agents.widgets.recipe.types.max_call_limit import MAX_CALL_LIMIT

from django_ag_ui.agent.types.throttle import Throttle


@dataclass(frozen=True)
class WidgetMount:
    """What `AGUIServer(widgets=)` takes: your widget `model` and the `pins` model over it.

    `read_only_tools` names server tools a refresh may call although they carry no
    `readOnlyHint`, and `client_tools` the browser tools that only read, which a refresh may
    ask the page to run: whoever refreshes is sent the arguments the saver's chat gave them.
    `action_tools` names the writing tools a model may bind a saved widget's buttons to, none
    by default, and `actions` binds buttons itself, by the name each sends, before any model
    is asked. Every click asks the viewer first.
    `throttle` limits live saves, each of which asks a model. One `evaluator` serves the whole
    process, so pass yours if you already have one.
    `call_limit` is how many different tool calls a live widget may read, from 1 to 50 and 8 by
    default: each refresh makes them again one after another, for each viewer.
    """

    model: type[AbstractWidget]
    pins: type[AbstractWidgetPin]
    read_only_tools: Collection[str] = ()
    client_tools: Collection[str] = ()
    action_tools: Collection[str] = ()
    actions: Mapping[str, ActionBinding] = field(default_factory=dict)
    throttle: Throttle | None = None
    evaluator: RecipeEvaluator = field(default_factory=RecipeEvaluator)
    call_limit: int = DEFAULT_CALL_LIMIT

    def __post_init__(self) -> None:
        if not 1 <= self.call_limit <= MAX_CALL_LIMIT:
            raise ImproperlyConfigured(
                f"WidgetMount(call_limit=) must be from 1 to {MAX_CALL_LIMIT}, "
                f"not {self.call_limit}"
            )


__all__ = ["WidgetMount"]
