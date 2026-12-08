from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.guides import Guide
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry)
    def move_event(event_id: int) -> str:
        return "moved"

    return registry


def _ids(guide: Guide, **kwargs: Any) -> list[str]:
    server = AGUIServer(_registry(), model=TestModel(), guides=[guide], **kwargs)
    return [error.id for error in server.check_guides()]


@pytest.mark.parametrize(
    ("tools", "kwargs", "ids"),
    [
        (("move_event",), {}, []),
        (("drag_to_slot",), {}, ["django_spec_agents.E004"]),
        (("drag_to_slot",), {"guide_client_tools": ["drag_to_slot"]}, []),
        (("read_attachment",), {}, ["django_spec_agents.E004"]),
        (("read_attachment",), {"attachment_store": DefaultAttachmentStore()}, []),
        (("render_a2ui",), {}, ["django_spec_agents.E004"]),
        (("render_a2ui",), {"config": build_ag_ui_config(a2ui_enabled=True)}, []),
    ],
    ids=["registry", "client", "declared-client", "no-store", "store", "no-a2ui", "a2ui"],
)
def test_a_guide_may_name_only_tools_the_mount_can_have(
    tools: tuple[str, ...], kwargs: dict[str, Any], ids: list[str]
) -> None:
    assert _ids(Guide("g", "G.", "Body.", tools=tools), **kwargs) == ids


@pytest.mark.parametrize(("budget", "ids"), [(None, []), (10, ["django_spec_agents.E006"])])
def test_an_auto_load_guide_over_the_mounts_budget_is_an_error(
    budget: int | None, ids: list[str]
) -> None:
    guide = Guide("g", "G.", "Body.", routes=("week",), auto_load=True)
    assert _ids(guide, guide_budget=budget) == ids
