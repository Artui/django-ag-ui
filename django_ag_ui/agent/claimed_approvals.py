from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Collection
from contextlib import aclosing
from datetime import timedelta
from typing import Any, cast

from pydantic_ai import AgentRunResult, RunContext
from pydantic_ai.capabilities import AbstractCapability, WrapRunHandler, WrapToolExecuteHandler
from pydantic_ai.messages import AgentStreamEvent, PartStartEvent, ToolCallPart
from pydantic_ai.tools import ToolDefinition

_logger = logging.getLogger("django_ag_ui.agent")


class ClaimedApprovals(AbstractCapability[Any]):
    """One request's claim on its answers; an answer is settled when used, else given back."""

    def __init__(
        self, steps: Any, *, asked_by: str, calls: Collection[str], run_id: str, lease: timedelta
    ) -> None:
        self._steps = steps
        self._asked_by = asked_by
        # Sorted: no two requests each hold a call the other lacks. A uuid: two may send one run id.
        self._calls = sorted(calls)
        self._claimed_by = f"{run_id}:{uuid.uuid4().hex}"
        self._lease = lease
        self._held: set[str] = set()

    async def take(self) -> str | None:
        """Claim all or name another's; held before each await, so a cut-off claim goes back."""
        try:
            for call in self._calls:
                self._held.add(call)
                if not await self._steps.claim_approval(**self._claim(call), lease=self._lease):
                    await self.give_back()
                    return call
        except BaseException:
            await self.give_back()
            raise
        return None

    async def give_back(self) -> None:
        """Release the unsettled, kept in ``_held`` so a run cut off cannot still run the call."""
        for call in sorted(self._held):
            try:
                await self._steps.release_approval(**self._claim(call))
            except Exception:
                _logger.exception("django-ag-ui: could not give back the approval of %s", call)

    async def until_closed(self, stream: AsyncIterator[str]) -> AsyncIterator[str]:
        """``stream``, giving back at its end what a run that never reached its agent holds."""
        try:
            async with aclosing(cast("AsyncGenerator[str]", stream)) as chunks:
                async for chunk in chunks:
                    yield chunk
        finally:
            await self.give_back()

    async def wrap_run(
        self, ctx: RunContext[Any], *, handler: WrapRunHandler
    ) -> AgentRunResult[Any]:
        try:
            result = await handler()
            await self._settle_all()
            return result
        finally:
            await self.give_back()

    async def wrap_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: dict[str, Any],
        handler: WrapToolExecuteHandler,
    ) -> Any:
        held = call.tool_call_id in self._held
        if held and not await self._settle(call.tool_call_id):
            raise RuntimeError(f"another run took the approval of call {call.tool_call_id!r}")
        return await handler(args)

    async def on_event(self, ctx: RunContext[Any], *, event: AgentStreamEvent) -> None:
        if isinstance(event, PartStartEvent):
            await self._settle_all()

    async def _settle_all(self) -> None:
        for call in sorted(self._held):
            await self._settle(call)

    async def _settle(self, call: str) -> bool:
        settled = await self._steps.settle_approval(**self._claim(call))
        self._held.discard(call)
        return settled

    def _claim(self, call: str) -> dict[str, str]:
        return {
            "run_id": self._asked_by,
            "tool_call_id": call,
            "claimed_by": self._claimed_by,
        }


__all__ = ["ClaimedApprovals"]
