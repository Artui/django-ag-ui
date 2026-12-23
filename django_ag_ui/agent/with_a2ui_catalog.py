from __future__ import annotations

from typing import Any

from ag_ui.core import Context

from django_ag_ui.agent.dump_a2ui_catalog import dump_a2ui_catalog
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION


def with_a2ui_catalog(run_input: Any, catalog: Any) -> Any:
    """``run_input`` with ``catalog`` as its one A2UI schema entry."""
    entry = Context(description=A2UI_SCHEMA_CONTEXT_DESCRIPTION, value=dump_a2ui_catalog(catalog))
    others = [e for e in run_input.context if e.description != A2UI_SCHEMA_CONTEXT_DESCRIPTION]
    return run_input.model_copy(update={"context": [*others, entry]})


__all__ = ["with_a2ui_catalog"]
