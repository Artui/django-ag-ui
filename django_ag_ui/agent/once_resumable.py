from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import CallToolsNode, ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.ui._adapter import pending_tool_calls


@dataclass
class OnceResumable(AbstractCapability[Any]):
    """Calls ``act`` once, when a run has its first step to resume it from, or fails.
    Killed before that, it leaves nothing to resume. Outermost, it acts after the step store."""

    act: Callable[[], Awaitable[None]]
    _done: bool = field(default=False, init=False)

    async def after_node_run(self, ctx: RunContext[Any], *, node: Any, result: Any) -> Any:
        settled = isinstance(result, ModelRequestNode) or not pending_tool_calls(ctx.messages)
        if isinstance(node, CallToolsNode) and settled:
            await self.once()
        return result

    async def on_run_error(self, ctx: RunContext[Any], *, error: BaseException) -> Any:
        await self.once()
        raise error

    async def once(self) -> None:
        if not self._done:
            self._done = True
            await self.act()


__all__ = ["OnceResumable"]
