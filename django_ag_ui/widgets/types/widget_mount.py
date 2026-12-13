from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.recipe import RecipeEvaluator

from django_ag_ui.agent.types.throttle import Throttle


@dataclass(frozen=True)
class WidgetMount:
    """What `AGUIServer(widgets=)` takes: your widget `model` and the `pins` model over it.

    `read_only_tools` names server tools a refresh may call although they carry no
    `readOnlyHint`, and `client_tools` the browser tools that only read, which a refresh may
    ask the page to run. `throttle` limits live saves, each of which asks a model. One
    `evaluator` serves the whole process, so pass yours if you already have one.
    """

    model: type[AbstractWidget]
    pins: type[AbstractWidgetPin]
    read_only_tools: Collection[str] = ()
    client_tools: Collection[str] = ()
    throttle: Throttle | None = None
    evaluator: RecipeEvaluator = field(default_factory=RecipeEvaluator)


__all__ = ["WidgetMount"]
