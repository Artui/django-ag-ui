from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.connectors import ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore

pytestmark = pytest.mark.django_db(transaction=True)

DECLARED = {"supported": True, "approvals": True, "interrupts": True}


def _factory(registry: ToolRegistry, config: Any) -> Agent[Any, Any]:
    return Agent(TestModel())


def _connectors() -> dict[str, Any]:
    return {"connectors": ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())}


def _declared(**kwargs: Any) -> Any:
    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(),
        csrf_exempt=True,
        require_authenticated=False,
        id="caps",
        namespace="caps",
        **kwargs,
    )
    return server.capabilities_document().get("humanInTheLoop")


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"agent_factory": _factory},
        {"config": build_ag_ui_config(tool_guard=ToolGuardConfig(enabled=False))},
    ],
    ids=["guard-off", "agent-factory", "guard-explicitly-off"],
)
def test_a_mount_with_connectors_declares_approvals_whatever_the_guard_says(
    extra: dict[str, Any],
) -> None:
    assert _declared(**_connectors(), **extra) == DECLARED


@pytest.mark.parametrize("extra", [{}, {"agent_factory": _factory}], ids=["bare", "agent-factory"])
def test_a_mount_without_connectors_or_a_guard_declares_nothing(extra: dict[str, Any]) -> None:
    assert _declared(**extra) is None
