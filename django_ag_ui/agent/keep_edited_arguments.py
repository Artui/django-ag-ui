from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from pydantic_ai import AgentRunResult, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.tools import DeferredToolRequests


class KeepEditedArguments(AbstractCapability[Any]):
    """Has a run whose tool asks again end on the call as ``edited``, which is what it holds."""

    def __init__(self, edited: Mapping[str, dict[str, Any]]) -> None:
        self._edited = edited

    async def after_run(
        self, ctx: RunContext[Any], *, result: AgentRunResult[Any]
    ) -> AgentRunResult[Any]:
        if not isinstance(result.output, DeferredToolRequests):
            return result
        asked = {call.tool_call_id for call in result.output.approvals}
        messages = result.all_messages()
        at = max(i for i, message in enumerate(messages) if isinstance(message, ModelResponse))
        # A call this run's model made is another one, though it may reuse the id.
        if messages[at].run_id != ctx.run_id:
            parts = [
                replace(part, args=self._edited[part.tool_call_id])
                if isinstance(part, ToolCallPart)
                and part.tool_call_id in asked & self._edited.keys()
                else part
                for part in messages[at].parts
            ]
            messages[at] = replace(messages[at], parts=parts)
        return result


__all__ = ["KeepEditedArguments"]
