from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.policy.audit.utils import (
    acting_user_id,
    agent_chain,
    impersonated_subject,
)
from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    WrapToolExecuteHandler,
)
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import (
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
    ToolDefinition,
)

from django_ag_ui.agent.build_client_context_toolset import TOOL_NAME as CLIENT_CONTEXT_TOOL
from django_ag_ui.answers.read_only_tools import ReadOnlyTools
from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun

AUDIT_TOOL_NAME = "answers.shared_run"


@dataclass
class SharedAnswerTools(AbstractCapability[Any]):
    """A shared run's tools: ``readOnlyHint`` only, each failed call noted, one audit entry.

    It wraps ``ReadOnlyTools`` so it notes and answers a deferred call first."""

    run: SharedAnswerRun
    audit_logger: AuditLogger
    _started: float = field(default=0.0, init=False)

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(wraps=[ReadOnlyTools])

    async def before_run(self, ctx: RunContext[Any]) -> None:
        self._started = time.perf_counter()

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool for tool in tool_defs if _kept(tool)]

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

    async def after_run(
        self, ctx: RunContext[Any], *, result: AgentRunResult[Any]
    ) -> AgentRunResult[Any]:
        self._record(ctx.deps, None)
        return result

    async def on_run_error(
        self, ctx: RunContext[Any], *, error: BaseException
    ) -> AgentRunResult[Any]:
        self._record(ctx.deps, f"{type(error).__name__}: the run stored no answer")
        raise error

    def _record(self, deps: Any, error: str | None) -> None:
        failed = sorted(set(self.run.failed))
        named = {
            "skill": self.run.skill,
            "subject_id": self.run.subject_id,
            "key": self.run.key,
            "reader": self.run.reader,
            "degraded": bool(failed),
            "failed_tools": failed,
        }
        self.audit_logger.record(
            AuditEvent(
                tool_name=AUDIT_TOOL_NAME,
                arguments_repr=json.dumps(named, sort_keys=True),
                duration_ms=(time.perf_counter() - self._started) * 1000.0,
                success=error is None,
                error=error,
                chain=agent_chain(deps),
                impersonated=impersonated_subject(deps),
                user_id=acting_user_id(deps),
            )
        )


def _kept(tool: ToolDefinition) -> bool:
    return tool.name == CLIENT_CONTEXT_TOOL or ReadOnlyTools.declares_read_only(tool)


__all__ = ["SharedAnswerTools"]
