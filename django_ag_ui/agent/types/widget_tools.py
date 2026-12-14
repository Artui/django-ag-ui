from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django_spec_agents import ToolGuard
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from pydantic_ai.capabilities import AbstractCapability


@dataclass(frozen=True)
class WidgetTools:
    """What one caller's tool calls run with when no run makes them."""

    toolsets: list[Any]
    capabilities: list[AbstractCapability[Any]]
    deps: AgentDeps
    guard: ToolGuard
    audit_logger: AuditLogger
    prompts: Mapping[str, str]


__all__ = ["WidgetTools"]
