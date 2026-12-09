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
    ToolDenied,
)

from django_ag_ui.answers.read_only_tools import DENIED, ReadOnlyTools
from django_ag_ui.answers.types.answer_run import AnswerRun


@dataclass
class FailedToolCalls(AbstractCapability[Any]):
    """Notes a per-principal run's failed calls: raised, or denied for want of an approver.

    It wraps ``ReadOnlyTools`` so it answers a call that asks for approval first."""

    run: AnswerRun

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(wraps=[ReadOnlyTools])

    async def handle_deferred_tool_calls(
        self, ctx: RunContext[Any], *, requests: DeferredToolRequests
    ) -> DeferredToolResults:
        self.run.failed.extend(call.tool_name for call in requests.approvals)
        approvals = {call.tool_call_id: ToolDenied(DENIED) for call in requests.approvals}
        return DeferredToolResults(approvals=dict(approvals))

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
