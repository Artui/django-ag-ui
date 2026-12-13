from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    WrapToolExecuteHandler,
)
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tools import (
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
    ToolDefinition,
)

from django_ag_ui.answers.read_only_tools import ReadOnlyTools
from django_ag_ui.answers.types.answer_run import AnswerRun


@dataclass
class FailedToolCalls(AbstractCapability[Any]):
    """Notes a per-principal run's failed calls: raised, or refused for want of an approver.

    It wraps ``ReadOnlyTools`` so it notes and answers a deferred call first."""

    run: AnswerRun

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(wraps=[ReadOnlyTools])

    async def handle_deferred_tool_calls(
        self, ctx: RunContext[Any], *, requests: DeferredToolRequests
    ) -> DeferredToolResults:
        self.run.failed.extend(call.tool_name for call in [*requests.approvals, *requests.calls])
        return ReadOnlyTools.refuse(requests)

    async def wrap_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: Any,
        handler: WrapToolExecuteHandler,
    ) -> Any:
        try:
            return await handler(args)
        except Exception:
            self.run.failed.append(call.tool_name)
            raise


__all__ = ["FailedToolCalls"]
