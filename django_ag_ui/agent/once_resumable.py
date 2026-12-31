from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import CallToolsNode, ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.ui._adapter import pending_tool_calls


@dataclass
class OnceResumable(AbstractCapability[Any]):
    """Calls ``act`` once a run can be resumed: at its first model request, which ``keep`` stores,
    or earlier, once the calls it was sent answers to are settled, or as it fails."""

    keep: Callable[[Sequence[ModelMessage]], Awaitable[bool]]
    """Stores the history of the first request; false where a resume could not go on from it."""
    act: Callable[[], Awaitable[None]]
    _done: bool = field(default=False, init=False)

    async def before_model_request(self, ctx: RunContext[Any], request_context: Any) -> Any:
        # Outermost, so this is the history before any compaction.
        if not self._done and await self.keep(ctx.messages):
            await self.once()
        return request_context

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
