from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext, ToolDefinition


@dataclass
class ReadOnlyTools(AbstractCapability[Any]):
    """Keeps only tools that declare ``readOnlyHint`` true or are named in ``read_only_tools``."""

    read_only_tools: Iterable[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        self.read_only_tools = frozenset(self.read_only_tools)

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool for tool in tool_defs if self._is_read_only(tool)]

    def _is_read_only(self, tool: ToolDefinition) -> bool:
        if tool.name in self.read_only_tools:
            return True
        annotations = (tool.metadata or {}).get("annotations")
        return isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True


__all__ = ["ReadOnlyTools"]
