from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset


@dataclass
class CapabilityToolset(WrapperToolset[Any]):
    """An agent's toolset for a call no run makes: the context names the agent's capabilities.

    A capability's own tools refuse to be listed under a context that does not name it."""

    capabilities: dict[str, AbstractCapability[Any]]

    async def for_run(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        return await super().for_run(self._known(ctx))

    async def for_run_step(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        return await super().for_run_step(self._known(ctx))

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        return await super().get_tools(self._known(ctx))

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        return await super().call_tool(name, tool_args, self._known(ctx), tool)

    def _known(self, ctx: RunContext[Any]) -> RunContext[Any]:
        return replace(ctx, capabilities=self.capabilities)


__all__ = ["CapabilityToolset"]
