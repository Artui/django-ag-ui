from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import (
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
    ToolDefinition,
    ToolDenied,
)

DENIED = "An answer run cannot ask for approval, so this call did not run."


@dataclass
class ReadOnlyTools(AbstractCapability[Any]):
    """Keeps tools that declare ``readOnlyHint`` true or are named in ``read_only_tools``.

    Denies every call that asks for approval: an answer run has no one to ask."""

    read_only_tools: Iterable[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        self.read_only_tools = frozenset(self.read_only_tools)

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool for tool in tool_defs if self._is_read_only(tool)]

    async def handle_deferred_tool_calls(
        self, ctx: RunContext[Any], *, requests: DeferredToolRequests
    ) -> DeferredToolResults:
        approvals = {call.tool_call_id: ToolDenied(DENIED) for call in requests.approvals}
        return DeferredToolResults(approvals=dict(approvals))

    def _is_read_only(self, tool: ToolDefinition) -> bool:
        return tool.name in self.read_only_tools or self.declares_read_only(tool)

    @staticmethod
    def declares_read_only(tool: ToolDefinition) -> bool:
        annotations = (tool.metadata or {}).get("annotations")
        return isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True


__all__ = ["ReadOnlyTools"]
